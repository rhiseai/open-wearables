"""drop the sample columns and event indexes the release before still used

Revision ID: 3d9c51f0a7e2
Revises: f18d7a6e9c45

id, external_id, is_daily_total and created_at stayed on the table while the release that stopped using them
rolled out next to the one that did (RHISE-10888), and so did event_record's unique indexes for `meal` alone.
Databases upgraded before that dropped them already.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3d9c51f0a7e2"
down_revision: Union[str, None] = "f18d7a6e9c45"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Catalog-only: the columns' bytes stay in existing rows until they are rewritten; the id's index goes at once.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE series_sample
            DROP COLUMN IF EXISTS id, DROP COLUMN IF EXISTS external_id,
            DROP COLUMN IF EXISTS is_daily_total, DROP COLUMN IF EXISTS created_at
    """)

    with op.get_context().autocommit_block():
        # Production's role cancels a statement after 30 s, and a concurrent drop waits for every open transaction.
        op.execute("SET statement_timeout = '15min'")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_event_record_meal_source_external_id")
        new_index = op.get_bind().execute(sa.text("SELECT to_regclass('ix_event_record_source_time_new')")).scalar()
        if new_index:
            op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_event_record_source_time")
            op.execute("ALTER INDEX ix_event_record_source_time_new RENAME TO ix_event_record_source_time")


def downgrade() -> None:
    # The event indexes come back with the downgrade of 56739737c41a. Rewrites the table to fill the id.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "series_sample",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
    )
    op.create_primary_key("series_sample_pkey", "series_sample", ["id"])
    op.add_column("series_sample", sa.Column("external_id", sa.String(length=100), nullable=True))
    op.add_column("series_sample", sa.Column("is_daily_total", sa.Boolean(), nullable=True))
    op.add_column(
        "series_sample",
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
