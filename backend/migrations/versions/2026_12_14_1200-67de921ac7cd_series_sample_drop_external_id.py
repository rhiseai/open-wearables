"""series sample: no Garmin epoch left to be found by external_id

Fork: the column stays until every writer runs without it (RHISE-10888); a later migration drops it.

Revision ID: 67de921ac7cd
Revises: 5d2f8a91c3e6

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "67de921ac7cd"
down_revision: Union[str, None] = "5d2f8a91c3e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The aggregate backfill step that told Garmin epochs apart by their external_id.
_EPOCH_WINDOWS = "aggregate_backfill:garmin_epoch_windows"


def upgrade() -> None:
    bind = op.get_bind()
    has_garmin_samples = bind.execute(
        sa.text("""
            SELECT EXISTS (
                SELECT 1 FROM data_source d
                WHERE d.provider = 'garmin' AND EXISTS (SELECT 1 FROM series_sample s WHERE s.data_source_id = d.id)
            )
        """)
    ).scalar()
    done = bind.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM data_migration WHERE name = :name)"), {"name": _EPOCH_WINDOWS}
    ).scalar()
    if has_garmin_samples and not done:
        raise RuntimeError(
            "series_sample still holds Garmin epochs without their window, found by the ignored external_id."
            " Upgrade to 0.11 first and wait until its aggregate backfill has set them"
            f" (data_migration row {_EPOCH_WINDOWS}), then upgrade again."
        )


def downgrade() -> None:
    pass
