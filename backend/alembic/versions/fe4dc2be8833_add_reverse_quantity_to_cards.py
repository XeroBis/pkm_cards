"""add reverse_quantity to cards

Tracks how many of a collection row's owned copies are reverse holo
prints, independent of the total quantity -- same split pattern as
wdc_quantity (see documentation/data-model.md's `cards` entry), but
purely a physical-print distinction with no legality/allocation meaning,
so unlike wdc_quantity it isn't excluded from set-completion counts.

Revision ID: fe4dc2be8833
Revises: 0242dde01858
Create Date: 2026-07-29 18:38:06.444591

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "fe4dc2be8833"
down_revision: str | Sequence[str] | None = "0242dde01858"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "cards",
        sa.Column("reverse_quantity", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("cards", "reverse_quantity")
