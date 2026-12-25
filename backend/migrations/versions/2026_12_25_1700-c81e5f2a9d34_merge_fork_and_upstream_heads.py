"""merge the fork's and upstream's heads after the Connect app settings

Revision ID: c81e5f2a9d34
Revises: b6f13d8e5a47, 5d2f8a91c3e6

Upstream's 8f27591bb5d8 to 5d2f8a91c3e6 (RHISE-10623, batch 5) follow 56739737c41a, which b6f13d8e5a47
already joined with the fork's chain. No existing file is re-pointed.

"""

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "c81e5f2a9d34"
down_revision: Union[str, Sequence[str], None] = ("b6f13d8e5a47", "5d2f8a91c3e6")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
