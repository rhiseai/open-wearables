"""user short ids

Revision ID: d5b2e8f31a69
Revises: c4a1f7d20e58

Existing users are numbered in creation order here; the trigger numbers every later insert.
Locks "user" only (see c4a1f7d20e58).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d5b2e8f31a69"
down_revision: Union[str, None] = "c4a1f7d20e58"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The n-th short id (0-based) counts up to the maximum, then down from -1; past the range the cast fails.
# A counter of issued ids moves in the inserting transaction, so a rollback gives the number back.
# Plain function bodies and triggers, so it runs on PostgreSQL 12 as well.
SHORT_ID_SQL = (
    """
    CREATE OR REPLACE FUNCTION nth_short_id(n bigint, max_value bigint) RETURNS bigint LANGUAGE sql IMMUTABLE AS $$
        SELECT CASE WHEN n <= max_value THEN n ELSE max_value - n END
    $$
    """,
    """
    CREATE OR REPLACE FUNCTION assign_user_short_id() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        INSERT INTO instance_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
        UPDATE instance_settings SET issued_user_short_ids = issued_user_short_ids + 1 WHERE id = 1
        RETURNING nth_short_id(issued_user_short_ids - 1, 2147483647) INTO NEW.short_id;
        RETURN NEW;
    END $$
    """,
    """
    CREATE TRIGGER assign_short_id BEFORE INSERT ON "user" FOR EACH ROW EXECUTE FUNCTION assign_user_short_id()
    """,
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "instance_settings",
        sa.Column("issued_user_short_ids", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("user", sa.Column("short_id", sa.Integer(), nullable=True))
    op.add_column(
        "user", sa.Column("issued_source_short_ids", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )
    for statement in SHORT_ID_SQL:
        op.execute(statement)
    op.execute("""
        UPDATE "user" u SET short_id = nth_short_id(numbered.n, 2147483647)
        FROM (SELECT id, row_number() OVER (ORDER BY created_at, id) - 1 AS n FROM "user") numbered
        WHERE u.id = numbered.id
    """)
    op.execute("""
        INSERT INTO instance_settings (id, issued_user_short_ids) SELECT 1, count(*) FROM "user"
        ON CONFLICT (id) DO UPDATE SET issued_user_short_ids = excluded.issued_user_short_ids
    """)
    op.alter_column("user", "short_id", nullable=False)
    op.create_unique_constraint("uq_user_short_id", "user", ["short_id"])


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute('DROP TRIGGER assign_short_id ON "user"')
    op.execute("DROP FUNCTION assign_user_short_id(), nth_short_id(bigint, bigint)")
    op.drop_constraint("uq_user_short_id", "user", type_="unique")
    op.drop_column("user", "issued_source_short_ids")
    op.drop_column("user", "short_id")
    op.drop_column("instance_settings", "issued_user_short_ids")
