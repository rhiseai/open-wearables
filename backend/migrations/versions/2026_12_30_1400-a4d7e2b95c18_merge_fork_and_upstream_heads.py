"""merge the fork's and upstream's heads after the drop of the long series key

Revision ID: a4d7e2b95c18
Revises: b6e1f4a92d70, 5c1e7a90b3d2

Upstream's 5c1e7a90b3d2 (RHISE-11073) follows d3a81f5c7e24, which b6e1f4a92d70 already joined with the fork's chain.
No existing file is re-pointed.

"""

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "a4d7e2b95c18"
down_revision: Union[str, Sequence[str], None] = ("b6e1f4a92d70", "5c1e7a90b3d2")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
