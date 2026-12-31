"""Oura's daily stress is stored as a stress score and follows the day as Oura measures it."""

from datetime import datetime, timezone
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models import HealthScore
from app.schemas.enums import HealthScoreCategory, ProviderName
from app.services.providers.oura.strategy import OuraStrategy
from tests.factories import UserConnectionFactory, UserFactory


@pytest.fixture
def strategy() -> OuraStrategy:
    return OuraStrategy()


def _stress(high: int | None, recovery: int | None, summary: str | None = None, **overrides: Any) -> dict[str, Any]:
    return {
        "id": "stress-1",
        "day": "2026-10-22",
        "stress_high": high,
        "recovery_high": recovery,
        "day_summary": summary,
        **overrides,
    }


def test_webhook_updates_the_same_day_as_it_goes_on(db: Session, strategy: OuraStrategy) -> None:
    user = UserFactory()
    UserConnectionFactory(user=user, provider="oura", provider_user_id="ring-1")
    payload = {"event_type": "create", "data_type": "daily_stress", "user_id": "ring-1", "object_id": "stress-1"}
    answers = [_stress(900, None), _stress(5400, 1800, "stressful"), _stress(5400, 1800, "stressful")]
    with patch.object(strategy.data_247, "_make_api_request", side_effect=answers):
        created, updated, replayed = (
            strategy.webhooks.process_payload(db, payload, trace)["records_saved"] for trace in ("a", "b", "c")
        )

    row = db.query(HealthScore).filter_by(user_id=user.id).one()
    assert (row.category, row.provider, row.value) == (HealthScoreCategory.STRESS, ProviderName.OURA, None)
    assert row.qualifier == "stressful"
    assert row.recorded_at == datetime(2026, 10, 22, tzinfo=timezone.utc)
    assert row.components == {
        "stress_high_seconds": {"value": 5400, "qualifier": None},
        "recovery_high_seconds": {"value": 1800, "qualifier": None},
    }
    assert (created.inserted, created.updated) == (1, 0)
    assert (updated.inserted, updated.updated) == (0, 1)
    assert (replayed.inserted, replayed.updated) == (0, 0)


def test_the_summary_alone_updates_the_day(db: Session, strategy: OuraStrategy) -> None:
    user = UserFactory()
    data = strategy.data_247
    data.save_daily_stress(db, data.normalize_daily_stress([_stress(900, 600)], user.id))

    counts = data.save_daily_stress(db, data.normalize_daily_stress([_stress(900, 600, "normal")], user.id))

    assert (counts.inserted, counts.updated) == (0, 1)
    assert db.query(HealthScore).filter_by(user_id=user.id).one().qualifier == "normal"


def test_no_stress_at_all_is_a_measured_day(strategy: OuraStrategy) -> None:
    (score,) = strategy.data_247.normalize_daily_stress([_stress(0, 0, "restored")], uuid4())

    assert score.components is not None
    assert score.components["stress_high_seconds"].value == 0


@pytest.mark.parametrize("raw", [_stress(None, None), _stress(900, 600, day=None), _stress(900, 600, day="not a day")])
def test_a_day_without_a_measurement_or_a_date_is_left_out(strategy: OuraStrategy, raw: dict[str, Any]) -> None:
    assert strategy.data_247.normalize_daily_stress([raw], uuid4()) == []


def test_history_import_stores_every_day(db: Session, strategy: OuraStrategy) -> None:
    user = UserFactory()

    def response(_db: Session, _user_id: Any, endpoint: str, **_kwargs: Any) -> dict[str, Any]:
        if endpoint.endswith("daily_stress"):
            return {"data": [_stress(900, 600), _stress(1200, 300, day="2026-10-23")]}
        return {"data": []}

    with patch.object(strategy.data_247, "_make_api_request", side_effect=response) as fetch:
        result = strategy.data_247.load_and_save_all(
            db,
            user.id,
            datetime(2026, 10, 22, tzinfo=timezone.utc),
            datetime(2026, 10, 24, tzinfo=timezone.utc),
        )

    assert result.failures == {}
    assert db.query(HealthScore).filter_by(user_id=user.id, category=HealthScoreCategory.STRESS).count() == 2
    (call,) = [call for call in fetch.call_args_list if call.args[2].endswith("daily_stress")]
    # A bare end date is that day's midnight to Oura: the window's last day would be left out.
    assert call.kwargs["params"] == {"start_date": "2026-10-22", "end_date": "2026-10-24T23:59:59"}
