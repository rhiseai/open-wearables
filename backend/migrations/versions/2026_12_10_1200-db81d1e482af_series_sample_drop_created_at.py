"""series sample drop created_at: does nothing

Fork: the column stays until every writer runs without it (RHISE-10888); a later migration drops it.

Revision ID: db81d1e482af
Revises: 020b44b2a5a2

"""

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "db81d1e482af"
down_revision: Union[str, None] = "020b44b2a5a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
