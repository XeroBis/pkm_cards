"""add card variant tables, drop flat quantity columns

Revision ID: efcbb43ba0f6
Revises: a9aaa3f424f3
Create Date: 2026-08-17 17:49:55.320373

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "efcbb43ba0f6"
down_revision: str | Sequence[str] | None = "a9aaa3f424f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema. See documentation/decisions.md's "Reverse Holo
    Variant Types" and data-model.md's `card_catalog_variants`/
    `card_variant_quantities`. Backfills every existing card_catalog row
    with an unconditional 'standard' variant row (the only one that's never
    gated -- 'reverse' and the ball-pattern variants are all scraped by
    catalog_refresh/variant_scraper.py, never assumed), and every existing
    cards row's flat quantity/wdc_quantity/reverse_quantity into
    'standard'/'reverse' card_variant_quantities *ownership* rows -- all
    existing WDC quantity is assigned to the 'standard' row, since the old
    schema had no way to know which of a card's WDC copies (if any) were
    reverse holo prints. This ownership backfill still creates a 'reverse'
    card_variant_quantities row for anyone who already had reverse_quantity
    > 0, even though 'reverse' isn't unconditionally in card_catalog_variants
    anymore -- preserving already-entered ownership data doesn't depend on
    the catalog-level row existing yet."""
    op.create_table(
        "card_catalog_variants",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("card_catalog_id", sa.Integer(), nullable=False),
        sa.Column("variant_type", sa.Text(), nullable=False),
        sa.Column("image_path_fr", sa.Text(), nullable=True),
        sa.Column("image_path_us", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["card_catalog_id"], ["card_catalog.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("card_catalog_id", "variant_type"),
    )
    op.create_table(
        "card_variant_quantities",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("card_id", sa.Integer(), nullable=False),
        sa.Column("variant_type", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("wdc_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(["card_id"], ["cards.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("card_id", "variant_type"),
    )

    # Every catalog card unconditionally gets a 'standard' row -- 'reverse'
    # and the ball-pattern variants are scraped, never assumed (see the
    # decision entry above).
    op.execute("""
        INSERT INTO card_catalog_variants (card_catalog_id, variant_type)
        SELECT id, 'standard' FROM card_catalog
        """)

    # Backfill existing cards.quantity/wdc_quantity into a 'standard' row
    # (all WDC quantity assigned here -- see docstring above), and
    # cards.reverse_quantity into a 'reverse' row when > 0.
    op.execute("""
        INSERT INTO card_variant_quantities (card_id, variant_type, quantity, wdc_quantity)
        SELECT id, 'standard', GREATEST(quantity - reverse_quantity, 0), wdc_quantity
        FROM cards
        WHERE GREATEST(quantity - reverse_quantity, 0) > 0
        """)
    op.execute("""
        INSERT INTO card_variant_quantities (card_id, variant_type, quantity, wdc_quantity)
        SELECT id, 'reverse', reverse_quantity, 0
        FROM cards
        WHERE reverse_quantity > 0
        """)
    # A card whose quantity was fully consumed by reverse_quantity (quantity
    # == reverse_quantity) still needs its WDC count preserved somewhere --
    # it has no 'standard' row from the insert above (0 standard copies), so
    # fold that WDC count into the 'reverse' row instead of losing it.
    op.execute("""
        UPDATE card_variant_quantities cvq
        SET wdc_quantity = c.wdc_quantity
        FROM cards c
        WHERE cvq.card_id = c.id
          AND cvq.variant_type = 'reverse'
          AND c.quantity = c.reverse_quantity
          AND c.wdc_quantity > 0
        """)

    op.drop_column("cards", "quantity")
    op.drop_column("cards", "wdc_quantity")
    op.drop_column("cards", "reverse_quantity")
    op.add_column(
        "collection_history",
        sa.Column("variant_type", sa.Text(), server_default="standard", nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("collection_history", "variant_type")
    op.add_column(
        "cards",
        sa.Column(
            "reverse_quantity",
            sa.INTEGER(),
            server_default=sa.text("0"),
            autoincrement=False,
            nullable=False,
        ),
    )
    op.add_column(
        "cards",
        sa.Column(
            "wdc_quantity",
            sa.INTEGER(),
            server_default=sa.text("0"),
            autoincrement=False,
            nullable=False,
        ),
    )
    op.add_column(
        "cards",
        sa.Column(
            "quantity",
            sa.INTEGER(),
            server_default=sa.text("0"),
            autoincrement=False,
            nullable=False,
        ),
    )
    op.execute("""
        UPDATE cards c
        SET quantity = COALESCE(totals.total_quantity, 0),
            wdc_quantity = COALESCE(totals.total_wdc_quantity, 0),
            reverse_quantity = COALESCE(reverse.reverse_quantity, 0)
        FROM (
            SELECT card_id, SUM(quantity) AS total_quantity, SUM(wdc_quantity) AS total_wdc_quantity
            FROM card_variant_quantities
            GROUP BY card_id
        ) totals
        LEFT JOIN (
            SELECT card_id, SUM(quantity) AS reverse_quantity
            FROM card_variant_quantities
            WHERE variant_type <> 'standard'
            GROUP BY card_id
        ) reverse ON reverse.card_id = totals.card_id
        WHERE c.id = totals.card_id
        """)
    op.alter_column("cards", "quantity", server_default=None)
    op.drop_table("card_variant_quantities")
    op.drop_table("card_catalog_variants")
