"""The local day of a row sent without a UTC offset: the user's timezone at that instant, else UTC (RHISE-8595).

A row with its own offset keeps it. Nothing is written into the rows: their zone_offset stays NULL.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.integrations.celery.tasks.fill_missing_sleep_scores_task import _MISSING_SCORES_QUERY
from app.integrations.rollup_queue import pop_dirty_days
from app.models import HealthScore, SeriesAggregate, SeriesSample, User
from app.repositories.data_point_series_repository import DataPointSeriesRepository
from app.repositories.health_score_repository import HealthScoreRepository
from app.repositories.local_day import offset_at_sql
from app.repositories.series_aggregate_repository import LOCAL_DAY
from app.repositories.series_rollup_repository import SeriesRollupRepository
from app.schemas.enums import ComputedBy, HealthScoreCategory, ProviderName, SeriesType
from app.schemas.model_crud.activities import TimeSeriesSampleCreate
from app.services.event_record_service import event_record_service
from tests.factories import (
    ApiKeyFactory,
    DataPointSeriesFactory,
    DataSourceFactory,
    EventRecordFactory,
    HealthScoreFactory,
    SeriesTypeDefinitionFactory,
    SleepDetailsFactory,
    UserFactory,
    roll_up_everything,
)
from tests.utils import api_key_headers

# 01:30 on 27 December in Dubai (UTC+4), still the 26th in UTC.
DUBAI_NIGHT = datetime(2025, 12, 26, 21, 30, tzinfo=timezone.utc)


def _steps(user: User, at: datetime, zone_offset: str | None = None, value: int = 500) -> SeriesSample:
    source = DataSourceFactory(user=user, provider=ProviderName.APPLE, source="apple")
    steps = SeriesTypeDefinitionFactory.get_or_create_steps()
    return DataPointSeriesFactory(
        mapping=source, series_type=steps, value=Decimal(value), recorded_at=at, zone_offset=zone_offset
    )


def _our_days(db: Session) -> list[tuple[date, str, Decimal | None]]:
    rows = db.query(SeriesAggregate, LOCAL_DAY).filter(SeriesAggregate.computed_by == ComputedBy.OPEN_WEARABLES)
    return sorted((day, row.zone_offset, row.sum) for row, day in rows)


class TestRollup:
    @pytest.mark.parametrize(
        ("user_timezone", "at", "day", "offset"),
        [
            ("Asia/Dubai", DUBAI_NIGHT, date(2025, 12, 27), "+04:00"),
            # 23:30 on 26 December in New York (UTC-5), the 27th in UTC.
            ("America/New_York", datetime(2025, 12, 27, 4, 30, tzinfo=timezone.utc), date(2025, 12, 26), "-05:00"),
            # The same wall clock in July is UTC-4: the offset at the instant, not the zone's standard one.
            ("America/New_York", datetime(2025, 7, 1, 3, 30, tzinfo=timezone.utc), date(2025, 6, 30), "-04:00"),
        ],
    )
    def test_a_sample_without_an_offset_lands_on_the_users_day(
        self, db: Session, user_timezone: str, at: datetime, day: date, offset: str
    ) -> None:
        sample = _steps(UserFactory(timezone=user_timezone), at)

        roll_up_everything(db)

        assert _our_days(db) == [(day, offset, Decimal("500"))]
        db.refresh(sample)
        assert sample.zone_offset is None

    def test_without_a_user_timezone_it_stays_on_its_utc_day(self, db: Session) -> None:
        _steps(UserFactory(), DUBAI_NIGHT)

        roll_up_everything(db)

        assert _our_days(db) == [(date(2025, 12, 26), "+00:00", Decimal("500"))]

    def test_a_sample_with_its_own_offset_ignores_the_user_timezone(self, db: Session) -> None:
        # 22:30 on the 26th at +01:00, though 02:30 on the 27th in Dubai.
        _steps(UserFactory(timezone="Asia/Dubai"), DUBAI_NIGHT, zone_offset="+01:00")

        roll_up_everything(db)

        assert _our_days(db) == [(date(2025, 12, 26), "+01:00", Decimal("500"))]


class TestDirtyDays:
    @staticmethod
    def _write(db: Session, zone_offset: str | None) -> list[date]:
        user = UserFactory(timezone="Asia/Dubai")
        sample = TimeSeriesSampleCreate(
            id=uuid4(),
            user_id=user.id,
            source="apple",
            recorded_at=DUBAI_NIGHT,
            zone_offset=zone_offset,
            value=Decimal("500"),
            series_type=SeriesType.steps,
        )
        DataPointSeriesRepository(SeriesSample).bulk_create(db, [sample])
        db.commit()
        return sorted(day for _, day in pop_dirty_days(10))

    def test_a_sample_without_an_offset_queues_every_day_an_offset_reaches(self, db: Session) -> None:
        assert self._write(db, None) == [date(2025, 12, 26), date(2025, 12, 27)]

    def test_a_sample_with_its_offset_queues_its_own_day(self, db: Session) -> None:
        assert self._write(db, "+04:00") == [date(2025, 12, 27)]

    def test_the_rollup_of_the_queued_days_writes_only_the_day_with_samples(self, db: Session) -> None:
        days = self._write(db, None)
        source_id = db.query(SeriesSample).one().data_source_id

        SeriesRollupRepository().roll_up(db, source_id, days)

        assert _our_days(db) == [(date(2025, 12, 27), "+04:00", Decimal("500"))]


class TestSummaries:
    @staticmethod
    def _get(client: TestClient, path: str, user: User, params: dict[str, str]) -> dict:
        response = client.get(
            f"/api/v1/users/{user.id}/{path}",
            headers=api_key_headers(ApiKeyFactory().plain_key),
            params=params,
        )
        assert response.status_code == 200, response.text
        return response.json()

    def test_activity_days_follow_the_stored_timezone(self, client: TestClient, db: Session) -> None:
        dubai = UserFactory(timezone="Asia/Dubai")
        utc = UserFactory()
        for user in (dubai, utc):
            _steps(user, DUBAI_NIGHT)
        roll_up_everything(db)
        params = {"start_date": "2025-12-26", "end_date": "2025-12-27"}

        dubai_days = self._get(client, "summaries/activity", dubai, params)["data"]
        utc_days = self._get(client, "summaries/activity", utc, params)["data"]

        assert [(d["date"], d["steps"]) for d in dubai_days] == [("2025-12-27", 500)]
        assert [(d["date"], d["steps"]) for d in utc_days] == [("2025-12-26", 500)]

    def test_activity_days_not_yet_rolled_up_follow_it_too(self, client: TestClient, db: Session) -> None:
        user = UserFactory(timezone="Asia/Dubai")
        _steps(user, DUBAI_NIGHT)
        params = {"start_date": "2025-12-26", "end_date": "2025-12-27"}

        days = self._get(client, "summaries/activity", user, params)["data"]

        assert [(d["date"], d["steps"]) for d in days] == [("2025-12-27", 500)]

    def test_day_resolution_timeseries_follows_it(self, client: TestClient, db: Session) -> None:
        user = UserFactory(timezone="Asia/Dubai")
        _steps(user, DUBAI_NIGHT)
        roll_up_everything(db)
        params = {
            "start_time": "2025-12-26T00:00:00Z",
            "end_time": "2025-12-28T00:00:00Z",
            "types": "steps",
            "resolution": "1day",
        }

        points = self._get(client, "timeseries", user, params)["data"]

        assert [(p["timestamp"], p["zone_offset"], p["value"]) for p in points] == [
            ("2025-12-27T00:00:00+04:00", "+04:00", 500)
        ]

    def test_sleep_wakes_on_the_users_day(self, client: TestClient, db: Session) -> None:
        user = UserFactory(timezone="Asia/Dubai")
        source = DataSourceFactory(user=user, provider=ProviderName.APPLE, source="apple")
        record = EventRecordFactory(
            mapping=source,
            category="sleep",
            type_="sleep_session",
            start_datetime=datetime(2025, 12, 26, 14, tzinfo=timezone.utc),
            end_datetime=DUBAI_NIGHT,
        )
        SleepDetailsFactory(event_record=record, is_nap=False)
        params = {"start_date": "2025-12-26", "end_date": "2025-12-27"}

        nights = self._get(client, "summaries/sleep", user, params)["data"]

        assert [n["date"] for n in nights] == ["2025-12-27"]


class TestSleepScores:
    @staticmethod
    def _night(user: User) -> object:
        source = DataSourceFactory(user=user, provider=ProviderName.APPLE, source="apple")
        record = EventRecordFactory(
            mapping=source,
            category="sleep",
            type_="sleep_session",
            start_datetime=datetime(2025, 12, 26, 14, tzinfo=timezone.utc),  # 18:00 in Dubai
            end_datetime=DUBAI_NIGHT,  # 01:30 on the 27th in Dubai
        )
        SleepDetailsFactory(event_record=record, sleep_total_duration_minutes=420, is_nap=False)
        return record

    @pytest.mark.parametrize(
        ("user_timezone", "wake"), [("Asia/Dubai", date(2025, 12, 27)), (None, date(2025, 12, 26))]
    )
    def test_the_score_is_on_the_local_wake_day(self, db: Session, user_timezone: str | None, wake: date) -> None:
        user = UserFactory(timezone=user_timezone)
        record = self._night(user)
        db.commit()

        event_record_service.mark_sleep_naps_after_write(db, user.id, record)

        score = db.query(HealthScore).filter(HealthScore.provider == ProviderName.INTERNAL).one()
        assert score.recorded_at.date() == wake
        assert score.zone_offset is None

    def test_the_fill_task_finds_the_local_wake_day(self, db: Session) -> None:
        user = UserFactory(timezone="Asia/Dubai")
        self._night(user)
        db.flush()

        rows = db.execute(
            _MISSING_SCORES_QUERY, {"cutoff": datetime(2025, 1, 1, tzinfo=timezone.utc), "user_id": user.id}
        )

        assert [(row.wake_date, row.local_end_datetime) for row in rows] == [
            (date(2025, 12, 27), datetime(2025, 12, 27, 1, 30, tzinfo=timezone.utc))
        ]


class TestRecoveryScores:
    def test_a_score_without_an_offset_is_on_the_users_day(self, db: Session) -> None:
        dubai = UserFactory(timezone="Asia/Dubai")
        utc = UserFactory()
        for user in (dubai, utc):
            HealthScoreFactory(
                data_source=DataSourceFactory(user=user, provider=ProviderName.WHOOP),
                category=HealthScoreCategory.RECOVERY,
                recorded_at=DUBAI_NIGHT,
                provider=ProviderName.WHOOP,
            )

        repo = HealthScoreRepository(HealthScore)
        first, last = date(2025, 12, 26), date(2025, 12, 27)

        assert [s["recovery_date"] for s in repo.get_recovery_scores(db, dubai.id, first, last)] == [last]
        assert [s["recovery_date"] for s in repo.get_recovery_scores(db, utc.id, first, last)] == [first]


def test_sql_and_python_agree_on_the_offset_at_an_instant(db: Session) -> None:
    """The offset the SQL rule stores is the one zoneinfo gives, across a DST change."""
    for at in (datetime(2025, 3, 9, 6, 59, tzinfo=timezone.utc), datetime(2025, 3, 9, 7, 1, tzinfo=timezone.utc)):
        offset = db.execute(
            text(f"SELECT {offset_at_sql('CAST(:at AS timestamptz)', "'America/New_York'")}"), {"at": at}
        )
        assert offset.scalar() == ("-05:00" if at.minute == 59 else "-04:00")
