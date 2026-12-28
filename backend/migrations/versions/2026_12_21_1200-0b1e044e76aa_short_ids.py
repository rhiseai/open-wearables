"""data source short ids

Revision ID: 0b1e044e76aa
Revises: d5b2e8f31a69

Existing data sources are numbered per user in creation order here; the trigger numbers every later insert.
Locks data_source only (see c4a1f7d20e58).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0b1e044e76aa"
down_revision: Union[str, None] = "d5b2e8f31a69"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SHORT_ID_SQL = (
    """
    CREATE OR REPLACE FUNCTION assign_data_source_short_id() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        UPDATE "user" SET issued_source_short_ids = issued_source_short_ids + 1 WHERE id = NEW.user_id
        RETURNING nth_short_id(issued_source_short_ids - 1, 32767) INTO NEW.short_id;
        RETURN NEW;
    END $$
    """,
    """
    CREATE TRIGGER assign_short_id BEFORE INSERT ON data_source
    FOR EACH ROW EXECUTE FUNCTION assign_data_source_short_id()
    """,
)

_SOURCES_PER_USER_LIMIT = 65536


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # The counters are updated below. Deleting a user locks its row and then its sources, so the rows go first here
    # too; an import's foreign key check still passes.
    op.execute('SELECT count(*) FROM (SELECT 1 FROM "user" ORDER BY id FOR NO KEY UPDATE) locked')
    op.add_column("data_source", sa.Column("short_id", sa.SmallInteger(), nullable=True))
    users_over, most = (
        op.get_bind()
        .execute(
            sa.text("""
                SELECT count(*), max(total) FROM (SELECT count(*) AS total FROM data_source GROUP BY user_id) per_user
                WHERE total > :limit
            """),
            {"limit": _SOURCES_PER_USER_LIMIT},
        )
        .one()
    )
    if users_over:
        raise RuntimeError(
            f"{users_over} user(s) have more than {_SOURCES_PER_USER_LIMIT} data sources (up to {most}), more than"
            " the short ids this upgrade numbers them with can hold. Merge or delete their duplicate data sources,"
            " then upgrade again."
        )
    for statement in SHORT_ID_SQL:
        op.execute(statement)
    op.execute("""
        UPDATE data_source d SET short_id = nth_short_id(numbered.n, 32767)
        FROM (
            SELECT id, row_number() OVER (PARTITION BY user_id ORDER BY created_at, id) - 1 AS n FROM data_source
        ) numbered
        WHERE d.id = numbered.id
    """)
    op.execute("""
        UPDATE "user" u SET issued_source_short_ids = sources.total
        FROM (SELECT user_id, count(*) AS total FROM data_source GROUP BY user_id) sources
        WHERE u.id = sources.user_id
    """)
    op.alter_column("data_source", "short_id", nullable=False)
    op.create_unique_constraint("uq_data_source_user_short_id", "data_source", ["user_id", "short_id"])


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TRIGGER assign_short_id ON data_source")
    op.execute("DROP FUNCTION assign_data_source_short_id()")
    op.drop_constraint("uq_data_source_user_short_id", "data_source", type_="unique")
    op.drop_column("data_source", "short_id")
