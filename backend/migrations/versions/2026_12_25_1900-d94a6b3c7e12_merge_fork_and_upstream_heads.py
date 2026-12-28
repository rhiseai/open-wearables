"""merge the fork's and upstream's heads after series_sample.external_id

Revision ID: d94a6b3c7e12
Revises: c81e5f2a9d34, 67de921ac7cd

Upstream's 67de921ac7cd (RHISE-10623, batch 6) follows 5d2f8a91c3e6, which c81e5f2a9d34 already joined
with the fork's chain. No existing file is re-pointed.

"""

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "d94a6b3c7e12"
down_revision: Union[str, Sequence[str], None] = ("c81e5f2a9d34", "67de921ac7cd")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
