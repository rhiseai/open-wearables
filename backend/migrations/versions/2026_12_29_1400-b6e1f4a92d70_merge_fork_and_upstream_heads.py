"""merge the fork's and upstream's heads after the series short key index

Revision ID: b6e1f4a92d70
Revises: 3d9c51f0a7e2, d3a81f5c7e24

Upstream's d3a81f5c7e24 (RHISE-10980) follows bc7919069555, which f18d7a6e9c45 already joined with the fork's chain.
No existing file is re-pointed.

"""

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "b6e1f4a92d70"
down_revision: Union[str, Sequence[str], None] = ("3d9c51f0a7e2", "d3a81f5c7e24")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
