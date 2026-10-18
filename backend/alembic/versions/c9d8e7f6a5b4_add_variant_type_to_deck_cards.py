"""add variant_type to deck_cards, deck_history, deck_upgrade_draft_cards

Makes deck allocation variant-aware -- a deck row now records which specific
print variant (standard/reverse/reverse Poké Ball/...) its copies are, the
same way card_variant_quantities already splits ownership. See
documentation/data-model.md's "Variant-aware deck allocation" and
documentation/ideas.md's now-resolved "Variant-aware deck allocation" entry
(this migration is what resolves it).

Every existing deck_cards/deck_upgrade_draft_cards row backfills to
'standard' -- the only variant every card has unconditionally, and matches
today's actual behavior (a deck's allocation was always drawn from the
card's combined total, and WDC promo copies are almost always 'standard'
prints per data-model.md's card_variant_quantities note).

Revision ID: c9d8e7f6a5b4
Revises: f79004ce0928
Create Date: 2026-08-19 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c9d8e7f6a5b4"
down_revision: str | Sequence[str] | None = "f79004ce0928"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "deck_cards",
        sa.Column("variant_type", sa.Text(), server_default="standard", nullable=False),
    )
    op.add_column("deck_history", sa.Column("variant_type", sa.Text(), nullable=True))
    op.add_column(
        "deck_upgrade_draft_cards",
        sa.Column("variant_type", sa.Text(), server_default="standard", nullable=False),
    )

    # Replace the card_id/catalog_id-only partial unique indexes with
    # variant-inclusive versions -- a deck can now hold several rows for the
    # same card, one per print variant.
    op.drop_index("ix_deck_cards_deck_id_card_id", table_name="deck_cards")
    op.drop_index("ix_deck_cards_deck_id_catalog_id", table_name="deck_cards")
    op.create_index(
        "ix_deck_cards_deck_id_card_id_variant",
        "deck_cards",
        ["deck_id", "card_id", "variant_type"],
        unique=True,
        postgresql_where=sa.text("card_id IS NOT NULL"),
    )
    op.create_index(
        "ix_deck_cards_deck_id_catalog_id_variant",
        "deck_cards",
        ["deck_id", "catalog_id", "variant_type"],
        unique=True,
        postgresql_where=sa.text("catalog_id IS NOT NULL"),
    )

    op.drop_constraint(
        "deck_upgrade_draft_cards_draft_id_catalog_id_key",
        "deck_upgrade_draft_cards",
        type_="unique",
    )
    op.create_unique_constraint(
        "deck_upgrade_draft_cards_draft_id_catalog_id_variant_type_key",
        "deck_upgrade_draft_cards",
        ["draft_id", "catalog_id", "variant_type"],
    )

    op.alter_column("deck_cards", "variant_type", server_default=None)
    op.alter_column("deck_upgrade_draft_cards", "variant_type", server_default=None)


def downgrade() -> None:
    """Collapse every card's variant rows back into one deck_cards row per
    (deck, card/catalog), summing quantity_in_deck/wdc_quantity_in_deck --
    same aggregation-then-replace pattern as efcbb43ba0f6's downgrade."""
    op.create_unique_constraint(
        "deck_upgrade_draft_cards_draft_id_catalog_id_key",
        "deck_upgrade_draft_cards",
        ["draft_id", "catalog_id"],
    )
    op.drop_constraint(
        "deck_upgrade_draft_cards_draft_id_catalog_id_variant_type_key",
        "deck_upgrade_draft_cards",
        type_="unique",
    )
    # Collapse duplicate (draft_id, catalog_id) rows across variants by
    # keeping the lowest id and summing deltas into it before the new
    # 2-column unique constraint above can hold.
    op.execute("""
        UPDATE deck_upgrade_draft_cards duc
        SET quantity_delta = totals.total_delta
        FROM (
            SELECT draft_id, catalog_id, MIN(id) AS keep_id,
                   SUM(quantity_delta) AS total_delta
            FROM deck_upgrade_draft_cards
            GROUP BY draft_id, catalog_id
        ) totals
        WHERE duc.id = totals.keep_id
        """)
    op.execute("""
        DELETE FROM deck_upgrade_draft_cards duc
        USING (
            SELECT draft_id, catalog_id, MIN(id) AS keep_id
            FROM deck_upgrade_draft_cards
            GROUP BY draft_id, catalog_id
        ) totals
        WHERE duc.draft_id = totals.draft_id
          AND duc.catalog_id = totals.catalog_id
          AND duc.id <> totals.keep_id
        """)
    op.drop_column("deck_upgrade_draft_cards", "variant_type")

    op.drop_index("ix_deck_cards_deck_id_card_id_variant", table_name="deck_cards")
    op.drop_index("ix_deck_cards_deck_id_catalog_id_variant", table_name="deck_cards")
    op.execute("""
        UPDATE deck_cards dc
        SET quantity_in_deck = totals.total_quantity,
            wdc_quantity_in_deck = totals.total_wdc_quantity
        FROM (
            SELECT deck_id, card_id, catalog_id, MIN(id) AS keep_id,
                   SUM(quantity_in_deck) AS total_quantity,
                   SUM(wdc_quantity_in_deck) AS total_wdc_quantity
            FROM deck_cards
            GROUP BY deck_id, card_id, catalog_id
        ) totals
        WHERE dc.id = totals.keep_id
        """)
    op.execute("""
        DELETE FROM deck_cards dc
        USING (
            SELECT deck_id, card_id, catalog_id, MIN(id) AS keep_id
            FROM deck_cards
            GROUP BY deck_id, card_id, catalog_id
        ) totals
        WHERE dc.deck_id = totals.deck_id
          AND dc.card_id IS NOT DISTINCT FROM totals.card_id
          AND dc.catalog_id IS NOT DISTINCT FROM totals.catalog_id
          AND dc.id <> totals.keep_id
        """)
    op.create_index(
        "ix_deck_cards_deck_id_card_id",
        "deck_cards",
        ["deck_id", "card_id"],
        unique=True,
        postgresql_where=sa.text("card_id IS NOT NULL"),
    )
    op.create_index(
        "ix_deck_cards_deck_id_catalog_id",
        "deck_cards",
        ["deck_id", "catalog_id"],
        unique=True,
        postgresql_where=sa.text("catalog_id IS NOT NULL"),
    )
    op.drop_column("deck_cards", "variant_type")

    op.drop_column("deck_history", "variant_type")
