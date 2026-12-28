"""series sample: a sample needs no id from its writer

Fork: the id column stays until every writer runs without it (RHISE-10888); a later migration drops it.

Revision ID: bad2e0ed50a3
Revises: 3f6b9c2d8e41

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "bad2e0ed50a3"
down_revision: Union[str, None] = "3f6b9c2d8e41"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Catalog-only. The release before writes the id itself, this one leaves it out, and both run during a deploy.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.alter_column("series_sample", "id", server_default=sa.text("gen_random_uuid()"))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.alter_column("series_sample", "id", server_default=None)
