"""
Tests for UserService.

Tests cover:
- Creating users with auto-generated ID and timestamp
- Updating users with auto-set updated_at
- Getting users by ID
- Deleting users
- Counting users in date range
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.integrations import rollup_queue
from app.integrations.redis_client import get_redis_client
from app.integrations.rollup_queue import mark_source_deleted_before, pop_dirty_days
from app.models import DataSource, SeriesAggregate, User
from app.models.archival_setting import ArchivalSetting
from app.repositories.series_aggregate_repository import LOCAL_DAY
from app.repositories.series_rollup_repository import SeriesRollupRepository
from app.schemas.enums import ComputedBy, ProviderName
from app.schemas.model_crud.user_management import UserCreate, UserUpdate
from app.schemas.providers.mobile_sdk import SleepState
from app.services.sdk.sleep_service import active_users_key, key, save_sleep_state, source_states_key
from app.services.user_service import user_service
from app.utils.exceptions import ConflictError, NotFoundError
from tests.factories import (
    DataPointSeriesFactory,
    DataSourceFactory,
    SeriesTypeDefinitionFactory,
    UserFactory,
    roll_up_everything,
)


class TestUserServiceCreate:
    """Test user creation with auto-generated fields."""

    def test_create_user_generates_id_and_timestamp(self, db: Session) -> None:
        """Should create user with auto-generated ID and created_at."""
        # Arrange
        payload = UserCreate(
            email="test@example.com",
            first_name="Test",
            last_name="User",
        )

        # Act
        user = user_service.create(db, payload)

        # Assert
        assert user.id is not None
        assert user.created_at is not None
        assert user.email == "test@example.com"
        assert user.first_name == "Test"
        assert user.last_name == "User"

        # Verify timestamp is recent (within last minute)
        assert (datetime.now(timezone.utc) - user.created_at).total_seconds() < 60

    def test_create_user_with_minimal_data(self, db: Session) -> None:
        """Should create user with only email."""
        # Arrange
        payload = UserCreate(email="minimal@example.com")

        # Act
        user = user_service.create(db, payload)

        # Assert
        assert user.id is not None
        assert user.created_at is not None
        assert user.email == "minimal@example.com"
        assert user.first_name is None
        assert user.last_name is None

    def test_create_user_with_external_user_id(self, db: Session) -> None:
        """Should create user with external_user_id."""
        # Arrange
        payload = UserCreate(
            email="external@example.com",
            external_user_id="ext_12345",
        )

        # Act
        user = user_service.create(db, payload)

        # Assert
        assert user.external_user_id == "ext_12345"

    def test_create_user_persists_to_database(self, db: Session) -> None:
        """Should persist user to database."""
        # Arrange
        payload = UserCreate(email="persist@example.com")

        # Act
        user = user_service.create(db, payload)

        # Assert - verify in database
        db_user = user_service.get(db, user.id)
        assert db_user is not None
        assert db_user.email == "persist@example.com"

    def test_create_user_duplicate_email_returns_409(self, db: Session) -> None:
        """Should raise 409 when registering with an already-used email."""
        UserFactory(email="taken@example.com")

        with pytest.raises(ConflictError) as exc_info:
            user_service.create(db, UserCreate(email="taken@example.com"))

        assert exc_info.value.status_code == 409


class TestUserServiceUpdate:
    """Test user update with auto-set updated_at."""

    def test_update_user_sets_updated_at(self, db: Session) -> None:
        """Should set updated_at when updating user."""
        # Arrange
        user = UserFactory(email="original@example.com")
        update_payload = UserUpdate(email="updated@example.com")

        # Act
        updated_user = user_service.update(db, user.id, update_payload)

        # Assert
        assert updated_user is not None
        assert updated_user.email == "updated@example.com"

    def test_update_user_partial_fields(self, db: Session) -> None:
        """Should update only specified fields."""
        # Arrange
        user = UserFactory(
            email="original@example.com",
            first_name="Original",
            last_name="Name",
        )
        update_payload = UserUpdate(first_name="Updated")

        # Act
        updated_user = user_service.update(db, user.id, update_payload)

        # Assert
        assert updated_user is not None
        assert updated_user.first_name == "Updated"
        assert updated_user.last_name == "Name"  # Unchanged
        assert updated_user.email == "original@example.com"  # Unchanged

    def test_update_nonexistent_user_returns_none(self, db: Session) -> None:
        """Should return None when updating non-existent user."""
        # Arrange
        fake_id = uuid4()
        update_payload = UserUpdate(email="new@example.com")

        # Act
        result = user_service.update(db, fake_id, update_payload, raise_404=False)

        # Assert
        assert result is None

    def test_update_user_with_raise_404(self, db: Session) -> None:
        """Should raise NotFoundError when updating non-existent user with raise_404=True."""
        # Arrange
        fake_id = uuid4()
        update_payload = UserUpdate(email="new@example.com")

        # Act & Assert
        with pytest.raises(NotFoundError) as exc_info:
            user_service.update(db, fake_id, update_payload, raise_404=True)

        assert exc_info.value.status_code == 404


class TestUserServiceGet:
    """Test getting users by ID."""

    def test_get_existing_user(self, db: Session) -> None:
        """Should retrieve existing user by ID."""
        # Arrange
        user = UserFactory(email="get@example.com")

        # Act
        retrieved = user_service.get(db, user.id)

        # Assert
        assert retrieved is not None
        assert retrieved.id == user.id
        assert retrieved.email == user.email

    def test_get_nonexistent_user_returns_none(self, db: Session) -> None:
        """Should return None for non-existent user."""
        # Arrange
        fake_id = uuid4()

        # Act
        result = user_service.get(db, fake_id)

        # Assert
        assert result is None

    def test_get_user_by_string_id(self, db: Session) -> None:
        """Should retrieve user using string ID."""
        # Arrange
        user = UserFactory(email="string@example.com")

        # Act
        retrieved = user_service.get(db, str(user.id))

        # Assert
        assert retrieved is not None
        assert retrieved.id == user.id


class TestUserServiceDelete:
    """Test user deletion."""

    def test_delete_existing_user(self, db: Session) -> None:
        """Should delete existing user."""
        # Arrange
        user = UserFactory(email="delete@example.com")
        user_id = user.id

        # Act
        user_service.delete(db, user_id)

        # Assert - user should no longer exist
        result = user_service.get(db, user_id)
        assert result is None

    def test_delete_user_drops_in_progress_sleep(self, db: Session) -> None:
        """A deleted user's Redis sleep state must not outlive them (RHISE-6107)."""
        # Arrange
        user = UserFactory(email="sleeping@example.com")
        user_id = str(user.id)
        night = datetime(2026, 10, 21, 2, 0, tzinfo=timezone.utc)
        state = SleepState(
            uuid=str(uuid4()),
            source_name="Apple Watch",
            device_model="Watch7,1",
            provider="apple",
            start_time=night,
            end_time=night + timedelta(hours=4),
            last_start_timestamp=night,
            last_end_timestamp=night + timedelta(hours=4),
        )
        save_sleep_state(user_id, state)
        redis_client = get_redis_client()
        assert redis_client.sismember(active_users_key(), user_id)

        # Act
        user_service.delete(db, user.id)

        # Assert
        assert not redis_client.sismember(active_users_key(), user_id)
        assert not redis_client.exists(key(user_id, state), source_states_key(user_id))

    def test_delete_nonexistent_user(self, db: Session) -> None:
        """Should handle deleting non-existent user gracefully."""
        # Arrange
        fake_id = uuid4()

        # Act & Assert - should not raise error
        user_service.delete(db, fake_id, raise_404=False)


class TestUserServiceGetCountInRange:
    """Test counting users in date range."""

    def test_get_count_in_range_with_users(self, db: Session) -> None:
        """Should count users created within date range."""
        # Arrange
        now = datetime.now(timezone.utc)
        week_ago = now - timedelta(days=7)
        two_weeks_ago = now - timedelta(days=14)

        # Create users at different times
        UserFactory(created_at=two_weeks_ago)  # Outside range
        UserFactory(created_at=week_ago + timedelta(days=1))  # Inside range
        UserFactory(created_at=now - timedelta(days=1))  # Inside range

        # Act
        count = user_service.get_count_in_range(db, week_ago, now)

        # Assert
        assert count == 2

    def test_get_count_in_range_empty_result(self, db: Session) -> None:
        """Should return 0 when no users in range."""
        # Arrange
        now = datetime.now(timezone.utc)
        future = now + timedelta(days=7)
        far_future = future + timedelta(days=7)

        UserFactory()  # Created now, outside future range

        # Act
        count = user_service.get_count_in_range(db, future, far_future)

        # Assert
        assert count == 0

    def test_get_count_in_range_boundary_inclusive(self, db: Session) -> None:
        """Should include users created at start boundary but exclude end boundary (half-open interval)."""
        # Arrange
        start = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        end = datetime(2024, 2, 1, 0, 0, 0, tzinfo=timezone.utc)  # End is exclusive

        # Create users at boundaries
        UserFactory(created_at=start)  # At start boundary (included)
        UserFactory(created_at=datetime(2024, 1, 31, 23, 59, 59, tzinfo=timezone.utc))  # Just before end (included)
        UserFactory(
            created_at=datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc),
        )  # Middle

        # Act
        count = user_service.get_count_in_range(db, start, end)

        # Assert
        assert count == 3

    def test_get_count_in_range_with_no_users(self, db: Session) -> None:
        """Should return 0 when no users exist at all."""
        # Arrange
        now = datetime.now(timezone.utc)
        week_ago = now - timedelta(days=7)

        # Act
        count = user_service.get_count_in_range(db, week_ago, now)

        # Assert
        assert count == 0


# 01:30 on 27 December in Dubai (UTC+4), still the 26th in UTC.
_DUBAI_NIGHT = datetime(2025, 12, 26, 21, 30, tzinfo=timezone.utc)


class TestFirstTimezone:
    """Days rolled up on UTC before the user's timezone was known are rolled up again once it is (RHISE-8595)."""

    @staticmethod
    def _steps_rolled_up(db: Session, user_timezone: str | None = None) -> tuple[User, DataSource]:
        user = UserFactory(timezone=user_timezone)
        source = DataSourceFactory(user=user, provider=ProviderName.APPLE, source="apple")
        steps = SeriesTypeDefinitionFactory.get_or_create_steps()
        DataPointSeriesFactory(mapping=source, series_type=steps, value=Decimal(500), recorded_at=_DUBAI_NIGHT)
        roll_up_everything(db)
        db.commit()
        return user, source

    @staticmethod
    def _our_days(db: Session) -> list[tuple[date, str, Decimal | None]]:
        rows = db.query(SeriesAggregate, LOCAL_DAY).filter(SeriesAggregate.computed_by == ComputedBy.OPEN_WEARABLES)
        return sorted((day, row.zone_offset, row.sum) for row, day in rows)

    def test_the_first_timezone_moves_a_utc_day_to_the_users_day(self, db: Session) -> None:
        user, source = self._steps_rolled_up(db)
        assert self._our_days(db) == [(date(2025, 12, 26), "+00:00", Decimal("500"))]

        user_service.update(db, user.id, UserUpdate(timezone="Asia/Dubai"))

        queued = pop_dirty_days(100)
        assert sorted(queued) == [(source.id, date(2025, 12, day)) for day in (25, 26, 27)]
        # Read from the samples until the rollup gets there
        assert self._our_days(db) == []
        SeriesRollupRepository().roll_up(db, source.id, [day for _, day in queued])
        assert self._our_days(db) == [(date(2025, 12, 27), "+04:00", Decimal("500"))]

    def test_a_changed_timezone_recomputes_nothing(self, db: Session) -> None:
        user, _ = self._steps_rolled_up(db, user_timezone="Europe/London")

        user_service.update(db, user.id, UserUpdate(timezone="Asia/Dubai"))

        assert pop_dirty_days(100) == []
        assert self._our_days(db) == [(date(2025, 12, 26), "+00:00", Decimal("500"))]

    def test_days_retention_emptied_keep_their_rows(self, db: Session) -> None:
        user, _ = self._steps_rolled_up(db)
        db.merge(ArchivalSetting(id=1, rollup_enabled=True, delete_after_days=30, deleted_before=date(2025, 12, 27)))
        db.commit()

        user_service.update(db, user.id, UserUpdate(timezone="Asia/Dubai"))

        assert pop_dirty_days(100) == []
        assert self._our_days(db) == [(date(2025, 12, 26), "+00:00", Decimal("500"))]

    def test_days_an_unfinished_retention_run_emptied_keep_their_rows(self, db: Session) -> None:
        user, source = self._steps_rolled_up(db)
        mark_source_deleted_before(source.id, date(2025, 12, 27))

        user_service.update(db, user.id, UserUpdate(timezone="Asia/Dubai"))

        assert pop_dirty_days(100) == []
        assert self._our_days(db) == [(date(2025, 12, 26), "+00:00", Decimal("500"))]

    def test_without_the_queue_the_rows_stay(self, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
        user, _ = self._steps_rolled_up(db)
        monkeypatch.setattr(rollup_queue, "queue_dirty_days", Mock(side_effect=RedisError("down")))

        updated = user_service.update(db, user.id, UserUpdate(timezone="Asia/Dubai"))

        assert updated is not None
        assert updated.timezone == "Asia/Dubai"
        assert self._our_days(db) == [(date(2025, 12, 26), "+00:00", Decimal("500"))]
