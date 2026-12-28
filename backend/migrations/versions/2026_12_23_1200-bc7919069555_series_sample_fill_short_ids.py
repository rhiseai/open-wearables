"""series sample fill short ids

Revision ID: bc7919069555
Revises: 0b1e044e76aa

A sample inserted without short ids gets them from its source and type. Release code fills them itself; this
covers a writer that does not, like an instance of the previous release still running during the upgrade, so
the background rewrite (rewrite_series_short_ids_task) leaves no row behind it.
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "bc7919069555"
down_revision: Union[str, None] = "0b1e044e76aa"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SHORT_ID_SQL = (
    # Until the old key columns go, a sample moved to another source or type keeps short ids that match
    """
    CREATE OR REPLACE FUNCTION restamp_series_sample_short_ids() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        SELECT u.short_id, d.short_id INTO NEW.user_short_id, NEW.source_short_id
        FROM data_source d JOIN "user" u ON u.id = d.user_id WHERE d.id = NEW.data_source_id;
        NEW.type_short_id := NEW.series_type_definition_id;
        RETURN NEW;
    END $$
    """,
    """
    CREATE TRIGGER restamp_short_ids BEFORE UPDATE OF data_source_id, series_type_definition_id ON series_sample
    FOR EACH ROW EXECUTE FUNCTION restamp_series_sample_short_ids()
    """,
    """
    CREATE TRIGGER fill_short_ids BEFORE INSERT ON series_sample
    FOR EACH ROW WHEN (NEW.user_short_id IS NULL) EXECUTE FUNCTION restamp_series_sample_short_ids()
    """,
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for statement in SHORT_ID_SQL:
        op.execute(statement)
    _restart_rewrite()


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TRIGGER fill_short_ids ON series_sample")
    op.execute("DROP TRIGGER restamp_short_ids ON series_sample")
    op.execute("DROP FUNCTION restamp_series_sample_short_ids()")
    _restart_rewrite()


def _restart_rewrite() -> None:
    """Rows written without the trigger, or columns recreated, may lack short ids, so the rewrite runs again. The
    start marker goes first: a rewrite finishing meanwhile holds it until its done marker is committed."""
    op.execute("DELETE FROM data_migration WHERE name = 'series_short_ids:started'")
    op.execute("DELETE FROM data_migration WHERE name = 'series_short_ids'")
