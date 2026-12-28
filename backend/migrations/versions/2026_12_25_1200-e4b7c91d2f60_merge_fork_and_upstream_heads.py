"""merge the fork's and upstream's heads after dropping is_daily_total

Revision ID: e4b7c91d2f60
Revises: a7d4c2e19b60, 020b44b2a5a2

The upstream sync of 2026-12-25 (RHISE-10628) brings upstream's bad2e0ed50a3 and 020b44b2a5a2 next to the
fork's a7d4c2e19b60. No existing file is re-pointed: deployed databases already recorded a7d4c2e19b60.

"""

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "e4b7c91d2f60"
down_revision: Union[str, Sequence[str], None] = ("a7d4c2e19b60", "020b44b2a5a2")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
