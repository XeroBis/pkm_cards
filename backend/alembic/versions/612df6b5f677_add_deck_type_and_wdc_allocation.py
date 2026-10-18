"""add deck_type to decks and wdc_quantity_in_deck to deck_cards

A "WDC deck" prioritizes WDC (not-tournament-legal) copies when cards are
added to it, falling back to regular copies once WDC copies run out (and vice
versa for normal decks) - see documentation/data-model.md's `deck_cards`
"WDC allocation-priority rule". deck_type is set at creation and immutable.

Revision ID: 612df6b5f677
Revises: c3d4e5f6a7b8
Create Date: 2026-07-09 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "612df6b5f677"
down_revision: str | Sequence[str] | None = "c3d4e5f6a7b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "decks",
        sa.Column("deck_type", sa.Text(), nullable=False, server_default="normal"),
    )
    op.create_check_constraint(
        "ck_decks_deck_type", "decks", "deck_type IN ('normal', 'wdc')"
    )
    op.add_column(
        "deck_cards",
        sa.Column(
            "wdc_quantity_in_deck", sa.Integer(), nullable=False, server_default="0"
        ),
    )


def downgrade() -> None:
    op.drop_column("deck_cards", "wdc_quantity_in_deck")
    op.drop_constraint("ck_decks_deck_type", "decks", type_="check")
    op.drop_column("decks", "deck_type")
