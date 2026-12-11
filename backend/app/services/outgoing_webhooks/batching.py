"""SDK-scoped coalescing for outgoing webhook events."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app.constants.webhooks.events import PRODUCT_TIMESERIES_EVENT_TYPES, SERIES_TYPE_TO_GROUP_EVENT
from app.utils.structured_logging import get_logger

logger = get_logger(__name__)

MAX_REALTIME_EVENTS_PER_SDK_BATCH = 64
RECENT_SESSION_WINDOW = timedelta(days=3)
_SESSION_EVENT_TYPES = frozenset({"sleep.created", "sleep.updated", "workout.created"})


def _is_recent(timestamp: object) -> bool:
    """Whether an ISO timestamp falls inside the window that survives historical suppression."""
    if not isinstance(timestamp, str):
        return False
    try:
        at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(timezone.utc) >= datetime.now(timezone.utc) - RECENT_SESSION_WINDOW


def _is_recent_session_event(event_type: str, payload: dict[str, Any]) -> bool:
    """Return whether a session event is recent enough to survive historical suppression."""
    if event_type not in _SESSION_EVENT_TYPES:
        return False
    return _is_recent(payload.get("data", {}).get("end_time"))


@dataclass
class PendingWebhook:
    event_type: str
    payload: dict[str, Any]
    channels: list[str] | None
    idempotency_key: str | None


@dataclass
class TimeseriesAggregate:
    user_id: UUID
    provider: str
    series_type: str
    sample_count: int = 0
    start_time: str | None = None
    end_time: str | None = None
    samples: list[dict[str, Any]] = field(default_factory=list)
    sync: dict[str, str] | None = None


class SDKWebhookBatch:
    """Collect and bound product events produced by one mobile SDK upload."""

    def __init__(self, batch_id: str, *, historical: bool) -> None:
        self.batch_id = batch_id
        self.historical = historical
        self._events: OrderedDict[str, PendingWebhook] = OrderedDict()
        self._timeseries: dict[tuple[UUID, str, str, str | None], TimeseriesAggregate] = {}
        self.coalesced = 0
        self.suppressed = 0

    def add(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        channels: list[str] | None,
        idempotency_key: str | None,
        coalesce_key: str | None,
    ) -> None:
        emit_from_historical = self.historical and _is_recent_session_event(event_type, payload)
        if self.historical and not emit_from_historical:
            self.suppressed += 1
            return
        key = coalesce_key or idempotency_key or f"{event_type}:{len(self._events)}"
        if key in self._events:
            self.coalesced += 1
            self._events[key] = PendingWebhook(event_type, payload, channels, idempotency_key)
            return
        if not emit_from_historical and len(self._events) + len(self._timeseries) >= MAX_REALTIME_EVENTS_PER_SDK_BATCH:
            self.suppressed += 1
            return
        self._events[key] = PendingWebhook(event_type, payload, channels, idempotency_key)

    def add_timeseries(
        self,
        *,
        user_id: UUID,
        provider: str,
        series_type: str,
        sample_count: int,
        start_time: str | None,
        end_time: str | None,
        samples: list[dict[str, Any]],
        sync: dict[str, str] | None = None,
    ) -> None:
        # A weigh-in is acted on like a session: its recent samples are neither muted with the
        # bulk series of a historical or large upload nor cut by the realtime cap.
        product = SERIES_TYPE_TO_GROUP_EVENT.get(series_type) in PRODUCT_TIMESERIES_EVENT_TYPES
        if self.historical:
            if product:
                samples = [sample for sample in samples if _is_recent(sample.get("timestamp"))]
            if not product or not samples:
                self.suppressed += 1
                return
            timestamps = [sample["timestamp"] for sample in samples]
            sample_count, start_time, end_time = len(samples), min(timestamps), max(timestamps)
        # Writes of different runs stay apart: each event names the run that produced it.
        run_id = sync.get("run_id") if sync else None
        key = (user_id, provider, series_type, run_id)
        aggregate = self._timeseries.get(key)
        if aggregate is None:
            if not product and len(self._events) + len(self._timeseries) >= MAX_REALTIME_EVENTS_PER_SDK_BATCH:
                self.suppressed += 1
                return
            aggregate = TimeseriesAggregate(user_id=user_id, provider=provider, series_type=series_type, sync=sync)
            self._timeseries[key] = aggregate
        else:
            self.coalesced += 1
        aggregate.sample_count += sample_count
        aggregate.samples.extend(samples)
        if start_time is not None and (aggregate.start_time is None or start_time < aggregate.start_time):
            aggregate.start_time = start_time
        if end_time is not None and (aggregate.end_time is None or end_time > aggregate.end_time):
            aggregate.end_time = end_time

    def flush(self) -> dict[str, int | bool]:
        """Enqueue the bounded aggregate after ingestion commits successfully."""
        # Lazy imports avoid a module cycle: events consults the active batch.
        from app.services.outgoing_webhooks.events import _emit_timeseries_batch_now, _enqueue_dispatch

        emitted = 0
        for pending in self._events.values():
            if _enqueue_dispatch(
                pending.event_type,
                pending.payload,
                channels=pending.channels,
                idempotency_key=pending.idempotency_key,
            ):
                emitted += 1
        # A historical batch holds only the recent samples of product series.
        for aggregate in self._timeseries.values():
            emitted += _emit_timeseries_batch_now(
                user_id=aggregate.user_id,
                provider=aggregate.provider,
                series_type=aggregate.series_type,
                sample_count=aggregate.sample_count,
                start_time=aggregate.start_time,
                end_time=aggregate.end_time,
                samples=aggregate.samples,
                sync=aggregate.sync,
            )
        summary: dict[str, int | bool] = {
            "historical": self.historical,
            "emitted": emitted,
            "coalesced": self.coalesced,
            "suppressed": self.suppressed,
        }
        logger.info("SDK webhook batch completed", batch_id=self.batch_id, **summary)
        return summary


_CURRENT_SDK_BATCH: ContextVar[SDKWebhookBatch | None] = ContextVar("current_sdk_webhook_batch", default=None)


def current_sdk_webhook_batch() -> SDKWebhookBatch | None:
    return _CURRENT_SDK_BATCH.get()


@contextmanager
def collect_sdk_webhooks(batch_id: str, *, historical: bool) -> Generator[SDKWebhookBatch]:
    batch = SDKWebhookBatch(batch_id, historical=historical)
    token = _CURRENT_SDK_BATCH.set(batch)
    try:
        yield batch
    finally:
        _CURRENT_SDK_BATCH.reset(token)
