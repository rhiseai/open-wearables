"""merge the fork's and upstream's heads after series sample short ids

Revision ID: f18d7a6e9c45
Revises: e07c5d4f8b23, bc7919069555

Upstream's 0b1e044e76aa and bc7919069555 (RHISE-10623, batch 8) follow 7045b6620672, which e07c5d4f8b23
already joined with the fork's chain. No existing file is re-pointed.

"""

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "f18d7a6e9c45"
down_revision: Union[str, Sequence[str], None] = ("e07c5d4f8b23", "bc7919069555")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
