"""user timezone

Revision ID: a7d4c2e19b60
Revises: 8c2e9dc56aa9

The user's IANA timezone (``Asia/Dubai``), which places a row sent without a UTC offset of its own on the
user's local day instead of its UTC day. Nullable, with no default: a plain ADD COLUMN, no table rewrite.

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7d4c2e19b60"
down_revision: Union[str, None] = "8c2e9dc56aa9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ADD COLUMN takes an ACCESS EXCLUSIVE lock on "user": behind a long transaction, fail fast and let the next
    # start retry instead of queueing every query behind it. SET LOCAL lasts for the migration's transaction.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("user", sa.Column("timezone", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("user", "timezone")
