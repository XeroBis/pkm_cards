"""replace is_wdc with wdc_quantity on cards

is_wdc was a single flag per collection row, so adding a second copy with a
different WDC status silently overwrote it instead of tracking both counts
(see documentation/data-model.md's `cards` entry). wdc_quantity tracks how
many of the owned copies are WDC, independent of the total quantity.

Revision ID: c3d4e5f6a7b8
Revises: f8423ae40bbf
Create Date: 2026-07-09 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3d4e5f6a7b8"
down_revision: str | Sequence[str] | None = "f8423ae40bbf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "cards",
        sa.Column("wdc_quantity", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute("UPDATE cards SET wdc_quantity = quantity WHERE is_wdc")
    op.drop_column("cards", "is_wdc")


def downgrade() -> None:
    op.add_column(
        "cards",
        sa.Column("is_wdc", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.execute("UPDATE cards SET is_wdc = true WHERE wdc_quantity > 0")
    op.drop_column("cards", "wdc_quantity")
