"""RHISE-8844: marking naps again in sleep history written before the 90-minute rule.

Each case writes a day through ``create_or_merge_sleep`` (which marks it by the
rule), then puts back the flags and scores the day had before RHISE-7780: no
session a nap, every session scored. The script must restore the rule's
flags and scores, report the change, and touch nothing on a second run.
"""

import importlib.util
from contextlib import nullcontext
from datetime import date, datetime, timezone
from pathlib import Path
from types import ModuleType
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import DataSource, EventRecord, HealthScore, SleepDetails
from app.schemas.enums import HealthScoreCategory, ProviderName
from app.services.event_record_service import event_record_service
from tests.factories import DataSourceFactory, UserFactory
from tests.services.test_sleep_nap_marking import _naps, _summary, _write

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "data_migrations" / "remark_sleep_naps.py"


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("remark_sleep_naps", _SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


remark_all = _load_module().remark_all

_START = datetime(2026, 10, 1, tzinfo=timezone.utc)
_END = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _as_before_the_rule(db: Session, source: DataSource, *days: date) -> None:
    """No session of the source is a nap, and every session of the days is scored, as before RHISE-7780."""
    record_ids = db.query(EventRecord.id).filter(EventRecord.data_source_id == source.id)
    db.execute(update(SleepDetails).where(SleepDetails.record_id.in_(record_ids)).values(is_nap=False))
    db.flush()
    db.expire_all()
    event_record_service._recompute_sleep_scores(db, source.user_id, set(days), fallback_timezone=None)
    db.commit()


def _scored_starts(db: Session, source: DataSource) -> set[str]:
    rows = (
        db.query(EventRecord.start_datetime)
        .join(HealthScore, HealthScore.event_record_id == EventRecord.id)
        .filter(EventRecord.data_source_id == source.id, HealthScore.category == HealthScoreCategory.SLEEP)
        .all()
    )
    return {start.strftime("%H:%M") for (start,) in rows}


def _flags(db: Session, source: DataSource) -> dict[str, bool]:
    db.expire_all()
    records = db.query(EventRecord).filter(EventRecord.data_source_id == source.id).all()
    return {record.start_datetime.strftime("%m-%d %H:%M"): bool(record.sleep_detail.is_nap) for record in records}


def _run(db: Session, *, apply: bool, user_ids: list[UUID] | None = None):  # noqa: ANN202
    return remark_all(lambda: nullcontext(db), _START, _END, user_ids=user_ids, apply=apply)


def test_a_whoop_night_stored_as_its_short_first_sleep_gets_its_night_back(db: Session) -> None:
    """The staging WHOOP night of Nov 3: 23:24-00:54 before a 3-hour wake, then the night."""
    source = DataSourceFactory(provider=ProviderName.WHOOP, source="whoop")
    _write(db, source, "2026-11-02T23:24:00", "2026-11-03T00:54:00", 75)
    _write(db, source, "2026-11-03T05:05:00", "2026-11-03T09:26:00", 248)
    _as_before_the_rule(db, source, date(2026, 11, 3))
    assert _naps(db, source) == {"23:24": False, "05:05": False}
    assert _scored_starts(db, source) == {"23:24", "05:05"}

    report = _run(db, apply=True)

    assert _naps(db, source) == {"23:24": True, "05:05": False}
    assert _scored_starts(db, source) == {"05:05"}
    summary = _summary(db, source, "2026-11-03")
    assert summary.duration_minutes == 248
    assert summary.nap_count == 1
    assert report.to_nap == {"whoop": 1}
    assert report.days == {"whoop": 1}
    assert report.users == {"whoop": {source.user_id}}


def test_an_apple_afternoon_nap_is_marked(db: Session) -> None:
    source = DataSourceFactory(provider=ProviderName.APPLE, source="apple_health_sdk")
    _write(db, source, "2026-11-15T23:00:00", "2026-11-16T07:00:00", 450)
    _write(db, source, "2026-11-16T14:00:00", "2026-11-16T15:00:00", 55)
    _as_before_the_rule(db, source, date(2026, 11, 16))

    _run(db, apply=True)

    assert _naps(db, source) == {"23:00": False, "14:00": True}
    assert _scored_starts(db, source) == {"23:00"}


def test_a_dry_run_reports_and_changes_nothing(db: Session) -> None:
    source = DataSourceFactory(provider=ProviderName.WHOOP, source="whoop")
    _write(db, source, "2026-10-23T23:27:00", "2026-10-24T00:34:00", 64)
    _write(db, source, "2026-10-24T02:58:00", "2026-10-24T09:02:00", 341)
    _as_before_the_rule(db, source, date(2026, 10, 24))

    report = _run(db, apply=False)

    assert report.to_nap == {"whoop": 1}
    db.expire_all()
    assert _naps(db, source) == {"23:27": False, "02:58": False}
    assert _scored_starts(db, source) == {"23:27", "02:58"}


def test_a_second_run_changes_nothing(db: Session) -> None:
    source = DataSourceFactory(provider=ProviderName.WHOOP, source="whoop")
    _write(db, source, "2026-11-02T23:24:00", "2026-11-03T00:54:00", 75)
    _write(db, source, "2026-11-03T05:05:00", "2026-11-03T09:26:00", 248)
    _as_before_the_rule(db, source, date(2026, 11, 3))
    _run(db, apply=True)

    report = _run(db, apply=True)

    assert report.sources == 1
    assert report.days == {}
    assert _naps(db, source) == {"23:24": True, "05:05": False}


def test_a_nap_the_source_flagged_is_kept(db: Session) -> None:
    source = DataSourceFactory(provider=ProviderName.OURA, source="oura")
    _write(db, source, "2026-11-15T23:00:00", "2026-11-16T02:00:00", 170)
    _write(db, source, "2026-11-16T12:00:00", "2026-11-16T16:00:00", 230, is_nap=True)

    report = _run(db, apply=True)

    assert report.days == {}
    assert _naps(db, source) == {"23:00": False, "12:00": True}


def test_only_the_named_users_and_the_window_are_touched(db: Session) -> None:
    named = DataSourceFactory(user=UserFactory(), provider=ProviderName.WHOOP, source="whoop")
    other = DataSourceFactory(user=UserFactory(), provider=ProviderName.WHOOP, source="whoop")
    for source in (named, other):
        _write(db, source, "2026-11-02T23:24:00", "2026-11-03T00:54:00", 75)
        _write(db, source, "2026-11-03T05:05:00", "2026-11-03T09:26:00", 248)
        _as_before_the_rule(db, source, date(2026, 11, 3))
    _write(db, named, "2026-09-02T23:24:00", "2026-09-03T00:54:00", 75)
    _write(db, named, "2026-09-03T05:05:00", "2026-09-03T09:26:00", 248)
    _as_before_the_rule(db, named, date(2026, 9, 3))

    _run(db, apply=True, user_ids=[named.user_id])

    assert _flags(db, named) == {
        "09-02 23:24": False,
        "09-03 05:05": False,
        "11-02 23:24": True,
        "11-03 05:05": False,
    }
    assert _flags(db, other) == {"11-02 23:24": False, "11-03 05:05": False}
