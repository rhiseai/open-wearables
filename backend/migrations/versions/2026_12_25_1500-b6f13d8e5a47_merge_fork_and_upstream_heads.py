"""merge the fork's and upstream's heads after reproductive health details

Revision ID: b6f13d8e5a47
Revises: e4b7c91d2f60, 56739737c41a

Upstream's db81d1e482af and 56739737c41a (RHISE-10623, batch 4) follow 020b44b2a5a2, which e4b7c91d2f60
already joined with the fork's chain. No existing file is re-pointed.

"""

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "b6f13d8e5a47"
down_revision: Union[str, Sequence[str], None] = ("e4b7c91d2f60", "56739737c41a")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
