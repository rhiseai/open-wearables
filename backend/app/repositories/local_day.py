"""The local day of a row, by one rule: the row's own ``zone_offset``, else the user's IANA ``timezone`` at that
instant (so DST is followed), else UTC.

The user's timezone is a fallback for rows a device sent without an offset (most Apple Health samples, Polar);
it is never written into those rows. Every reader and writer that places a row on a day goes through these
helpers, so the fallback lives here and can be taken out in one place.
"""

from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

from sqlalchemy import ColumnElement, Interval, cast, func, select
from sqlalchemy.orm import InstrumentedAttribute

from app.database import DbSession
from app.models import DataSource, User
from app.utils.dates import local_date

# A local day reaches up to 14 hours either side of its UTC date.
OFFSET_REACH = timedelta(hours=14)


def utc_midnight(day: date) -> datetime:
    return datetime.combine(day, time(), timezone.utc)


# --- Python --------------------------------------------------------------------------------------------------------


def stored_timezone(db_session: DbSession, user_id: UUID) -> str | None:
    """The user's IANA timezone, None when it was never set. Read once per call path, never per row."""
    return db_session.scalar(select(User.timezone).where(User.id == user_id))


def dirty_local_days(source_id: UUID, at: datetime, zone_offset: str | None) -> list[tuple[UUID, date]]:
    """The local days to roll up again for a row written at ``at``.

    A row with its own offset has one day. One without it has its user's day, which the write path does not
    look up: every day any offset reaches is queued instead, and the rollup places the row with the rule. A day
    the row does not fall on finds nothing to recompute and keeps what it has."""
    if zone_offset is not None:
        return [(source_id, local_date(at, zone_offset))]
    at = at.astimezone(timezone.utc)
    return [(source_id, day) for day in sorted({(at - OFFSET_REACH).date(), at.date(), (at + OFFSET_REACH).date()})]


# --- SQL text --------------------------------------------------------------------------------------------------------
# ``timezone`` below is an SQL expression yielding an IANA name: one of the subqueries here, or a joined column.


def source_timezone_sql(source: str) -> str:
    """The timezone of the user owning the data source ``source`` (a bind parameter such as ``:source_id``, or a
    column). On a bind parameter Postgres evaluates it once per statement (an InitPlan), not per row."""
    return (
        "(SELECT coalesce(tz_user.timezone, 'UTC') FROM data_source tz_source"
        f' JOIN "user" tz_user ON tz_user.id = tz_source.user_id WHERE tz_source.id = {source})'
    )


def user_timezone_sql(user: str) -> str:
    """The timezone of the user ``user`` (a bind parameter or a column)."""
    return f"(SELECT coalesce(tz_user.timezone, 'UTC') FROM \"user\" tz_user WHERE tz_user.id = {user})"


def timezone_column_sql(user_alias: str) -> str:
    """The timezone of a joined ``"user"`` row."""
    return f"coalesce({user_alias}.timezone, 'UTC')"


def local_clock_sql(alias: str, timezone: str, instant: str = "recorded_at") -> str:
    """The wall clock (``timestamp``) of ``{alias}.{instant}``."""
    at = f"{alias}.{instant}"
    return f"coalesce(({at} AT TIME ZONE 'UTC') + {alias}.zone_offset::interval, {at} AT TIME ZONE {timezone})"


def local_day_sql(alias: str, timezone: str, instant: str = "recorded_at") -> str:
    return f"({local_clock_sql(alias, timezone, instant)})::date"


def sample_day_sql(alias: str = "series_sample", timezone: str | None = None) -> str:
    """The local day of a series_sample row. Without ``timezone`` the user's is looked up per row through the row's
    data source: pass ``source_timezone_sql(":source_id")`` wherever the statement reads one source."""
    return local_day_sql(alias, timezone or source_timezone_sql(f"{alias}.data_source_id"))


def offset_text_sql(interval: str) -> str:
    """An interval written as an ISO offset, ``+04:00`` or ``-05:30``."""
    return f"(CASE WHEN {interval} < interval '0' THEN '-' || to_char(-({interval}), 'HH24:MI')" + (
        f" ELSE '+' || to_char({interval}, 'HH24:MI') END)"
    )


def offset_at_sql(at: str, timezone: str) -> str:
    """The ISO offset of ``timezone`` at the instant ``at``."""
    return offset_text_sql(f"(({at} AT TIME ZONE {timezone}) - ({at} AT TIME ZONE 'UTC'))")


def zone_offset_sql(alias: str, timezone: str, instant: str = "recorded_at") -> str:
    """The offset the rule places a row by: its own, else its user's timezone's at ``{alias}.{instant}``."""
    return f"coalesce({alias}.zone_offset, {offset_at_sql(f'{alias}.{instant}', timezone)})"


def every_series_type_sql(alias: str = "series_sample") -> str:
    """Every series type, spelled out: with it the (source, type, time) index bounds a source's time range on
    PostgreSQL 17, which cannot skip over the type and would otherwise read the source's whole history."""
    return f"{alias}.series_type_definition_id = ANY(ARRAY(SELECT id FROM series_type_definition))"


# --- SQLAlchemy expressions ------------------------------------------------------------------------------------------


def user_timezone(user_id: UUID) -> ColumnElement[str]:
    """The user's timezone, UTC without one: a subquery evaluated once per statement."""
    return select(func.coalesce(User.timezone, "UTC")).where(User.id == user_id).scalar_subquery()


def source_timezone(source_id: UUID) -> ColumnElement[str]:
    """The timezone of the user owning a data source, UTC without one: evaluated once per statement."""
    return (
        select(func.coalesce(User.timezone, "UTC"))
        .join(DataSource, DataSource.user_id == User.id)
        .where(DataSource.id == source_id)
        .scalar_subquery()
    )


def reading_timezone(user_id: UUID, requested: str | None) -> str | ColumnElement[str]:
    """The timezone a read places offset-less rows in: the one the request names, else the user's stored one."""
    return requested if requested is not None else user_timezone(user_id)


def local_wall_clock(
    instant: InstrumentedAttribute[datetime] | ColumnElement[datetime],
    zone_offset: InstrumentedAttribute[str | None] | ColumnElement[str | None],
    timezone: str | ColumnElement[str],
) -> ColumnElement[datetime]:
    """An instant as the local clock showed it (a ``timestamp``), for grouping rows into local days or hours:
    the row's own ``zone_offset``, else ``timezone`` (an IANA name, or ``user_timezone``/``reading_timezone``)."""
    return func.coalesce(
        func.timezone("UTC", instant) + cast(zone_offset, Interval),
        func.timezone(timezone, instant),
    )
