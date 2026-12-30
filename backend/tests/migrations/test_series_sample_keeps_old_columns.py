from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.factories import DataSourceFactory
from tests.utils.migrations import load_migration
from tests.utils.series_table import drop_migration

MIGRATIONS = (
    "2026_12_02_1200-bad2e0ed50a3_series_sample_drop_id.py",
    "2026_12_04_1200-020b44b2a5a2_series_sample_drop_is_daily_total.py",
    "2026_12_10_1200-db81d1e482af_series_sample_drop_created_at.py",
    "2026_12_14_1200-67de921ac7cd_series_sample_drop_external_id.py",
)


def test_the_release_before_and_this_one_both_write_samples_on_the_upgraded_table(db: Session) -> None:
    """Both run while a deploy rolls out: the older one names the old columns, this one leaves them out."""
    source = DataSourceFactory()
    db.flush()
    with Operations.context(MigrationContext.configure(connection=db.connection())):
        drop_migration.downgrade()  # both releases are older than the drop of the long key
    db.execute(
        text("""
            ALTER TABLE series_sample
                ADD COLUMN IF NOT EXISTS id uuid PRIMARY KEY, ADD COLUMN IF NOT EXISTS external_id varchar(100),
                ADD COLUMN IF NOT EXISTS is_daily_total boolean,
                ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now()
        """)
    )

    with Operations.context(MigrationContext.configure(connection=db.connection())):
        for name in MIGRATIONS:
            load_migration(name).upgrade()

    old_id = uuid4()
    db.execute(
        text("""
            INSERT INTO series_sample
                (id, external_id, data_source_id, recorded_at, value, series_type_definition_id, is_daily_total)
            VALUES (:id, 'old', :source, '2026-01-01T00:00:00Z', 1, 1, NULL)
        """),
        {"id": old_id, "source": source.id},
    )
    db.execute(
        text("""
            INSERT INTO series_sample (data_source_id, recorded_at, value, series_type_definition_id)
            VALUES (:source, '2026-01-01T00:01:00Z', 2, 1)
        """),
        {"source": source.id},
    )

    rows = db.execute(
        text(
            "SELECT id, external_id, is_daily_total, created_at FROM series_sample WHERE data_source_id = :source"
            " ORDER BY recorded_at"
        ),
        {"source": source.id},
    ).all()
    assert (rows[0].id, rows[0].external_id) == (old_id, "old")
    assert rows[1].id is not None
    assert rows[1].created_at is not None
