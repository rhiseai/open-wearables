"""merge the fork's and upstream's heads after provider token encryption

Revision ID: e07c5d4f8b23
Revises: d94a6b3c7e12, 7045b6620672

Upstream's 7045b6620672 (RHISE-10623, batch 7) follows 67de921ac7cd, which d94a6b3c7e12 already joined
with the fork's chain. No existing file is re-pointed.

"""

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "e07c5d4f8b23"
down_revision: Union[str, Sequence[str], None] = ("d94a6b3c7e12", "7045b6620672")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
