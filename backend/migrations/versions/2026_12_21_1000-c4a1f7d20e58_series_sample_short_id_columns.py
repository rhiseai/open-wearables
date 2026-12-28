"""series sample short id columns

Revision ID: c4a1f7d20e58
Revises: 7045b6620672

The first of the steps that give users, data sources and samples short ids. Each step locks one of those tables and
commits before the next: imports lock them in every order, so a migration holding two of them deadlocks with one.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4a1f7d20e58"
down_revision: Union[str, None] = "7045b6620672"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Catalog-only: no default, so existing rows are not rewritten. New writes fill them.
    op.add_column("series_sample", sa.Column("user_short_id", sa.Integer(), nullable=True))
    op.add_column("series_sample", sa.Column("source_short_id", sa.SmallInteger(), nullable=True))
    op.add_column("series_sample", sa.Column("type_short_id", sa.SmallInteger(), nullable=True))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("series_sample", "type_short_id")
    op.drop_column("series_sample", "source_short_id")
    op.drop_column("series_sample", "user_short_id")
