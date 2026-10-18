"""remove wdc quantity mechanism and wdc deck type

Phase 2 of the WDC rework (see documentation/ideas.md's now-removed "World
Championship Deck Sets - Phase 2" entry and decisions.md's "World
Championship Deck Sets"): WDC promo ownership is now tracked as plain
ownership of a real WDC catalog set's cards (Phase 1), so the old manual
wdc_quantity/wdc_quantity_in_deck mechanism and its WDC-pool allocation
priority are dropped entirely. The WDC-flagged copies themselves are deleted,
not folded into regular quantity/quantity_in_deck -- a WDC promo print was
never a real "standard" copy, so silently recategorizing it as one would
overstate ownership. Same reasoning as `_check_wdc_quantity`'s old
"quantity=0 deletes the variant row, last variant deletes the cards row"
pattern in routers/cards.py, applied here at the row level: a variant/deck
row whose whole quantity was WDC is deleted outright, not left at 0. No way
to recover which specific catalog card/year an old wdc_quantity count came
from, so there's no migration path to ownership of an actual WDC set's card
here -- it's just removed.

The 'wdc' deck_type is also dropped -- the user's explicit choice was to
delete existing wdc-typed decks outright (not convert them to 'normal'), and
add a new has_wdc_cards flag instead, cached on decks and recomputed by the
application whenever a deck's cards change (true if any of the deck's cards
belong to a card_catalog row with series = 'World Championships').

Revision ID: 6b9e3edccf48
Revises: 18f12aaacef2
Create Date: 2026-08-21 21:34:34.779895

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6b9e3edccf48"
down_revision: str | Sequence[str] | None = "18f12aaacef2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Combats can't be left dangling once a deck is gone -- see
    # data-model.md's "Delete-all decks cascades combats" for the same
    # pattern applied to a user-initiated deck wipe. deck_cards.deck_id has
    # no DB-level ON DELETE CASCADE (only deck_history/deck_upgrade_drafts
    # do), so it's deleted explicitly here too.
    op.execute("""
        DELETE FROM combats
        WHERE deck_a_id IN (SELECT id FROM decks WHERE deck_type = 'wdc')
           OR deck_b_id IN (SELECT id FROM decks WHERE deck_type = 'wdc')
        """)
    op.execute("""
        DELETE FROM deck_cards
        WHERE deck_id IN (SELECT id FROM decks WHERE deck_type = 'wdc')
        """)
    op.execute("DELETE FROM decks WHERE deck_type = 'wdc'")

    op.add_column(
        "decks",
        sa.Column(
            "has_wdc_cards", sa.Boolean(), nullable=False, server_default="false"
        ),
    )
    op.execute("""
        UPDATE decks
        SET has_wdc_cards = TRUE
        WHERE id IN (
            SELECT dc.deck_id
            FROM deck_cards dc
            LEFT JOIN cards c ON c.id = dc.card_id
            JOIN card_catalog cc
                ON cc.id = COALESCE(c.catalog_id, dc.catalog_id)
            WHERE cc.series = 'World Championships'
        )
        """)

    op.drop_constraint("ck_decks_deck_type", "decks", type_="check")
    op.create_check_constraint(
        "ck_decks_deck_type", "decks", "deck_type IN ('normal', 'phantom')"
    )

    # Delete the WDC-flagged portion instead of merging it into regular
    # quantity: reduce each row's quantity by its own wdc_quantity, then drop
    # any row (and, for cards, any now-variant-less parent row) that hit 0 --
    # mirrors the manual-edit "quantity=0 deletes the row" pattern above.
    op.execute("""
        UPDATE deck_cards
        SET quantity_in_deck = quantity_in_deck - wdc_quantity_in_deck
        WHERE wdc_quantity_in_deck > 0
        """)
    op.execute("DELETE FROM deck_cards WHERE quantity_in_deck <= 0")

    op.execute("""
        UPDATE card_variant_quantities
        SET quantity = quantity - wdc_quantity
        WHERE wdc_quantity > 0
        """)
    op.execute("DELETE FROM card_variant_quantities WHERE quantity <= 0")
    op.execute("""
        DELETE FROM cards
        WHERE id NOT IN (SELECT DISTINCT card_id FROM card_variant_quantities)
        """)

    op.drop_column("card_variant_quantities", "wdc_quantity")
    op.drop_column("deck_cards", "wdc_quantity_in_deck")


def downgrade() -> None:
    # Cannot restore the deleted WDC-flagged rows/quantity themselves --
    # upgrade() removes that data outright, same as any other delete. This
    # only restores the columns' structure (zeroed), not their old values.
    op.add_column(
        "deck_cards",
        sa.Column(
            "wdc_quantity_in_deck", sa.Integer(), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "card_variant_quantities",
        sa.Column("wdc_quantity", sa.Integer(), nullable=False, server_default="0"),
    )

    op.drop_constraint("ck_decks_deck_type", "decks", type_="check")
    op.create_check_constraint(
        "ck_decks_deck_type", "decks", "deck_type IN ('normal', 'wdc', 'phantom')"
    )

    op.drop_column("decks", "has_wdc_cards")
