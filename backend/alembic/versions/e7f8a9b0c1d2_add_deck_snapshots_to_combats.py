"""add deck snapshots to combats

Freezes each side's card list (names/quantities) onto the combat row at log
time, so viewing an old combat always shows the deck as it actually was then,
unaffected by later deck edits - see documentation/ideas.md's (now resolved)
"Snapshot decks at log time" entry and data-model.md's `combats` entry.

Existing combats are backfilled from each referenced deck's *current*
contents (the best available approximation, since their true historical
state at logging time was never recorded).

Revision ID: e7f8a9b0c1d2
Revises: d5e6f7a8b9c0
Create Date: 2026-07-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7f8a9b0c1d2"
down_revision: str | Sequence[str] | None = "d5e6f7a8b9c0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _snapshot_select() -> str:
    return """
        SELECT
            dc.deck_id,
            json_agg(json_build_object(
                'card_id', ca.id,
                'quantity_in_deck', dc.quantity_in_deck,
                'wdc_quantity_in_deck', dc.wdc_quantity_in_deck,
                'name', cc.name,
                'set_name', cc.set_name,
                'image_path', cc.image_path,
                'supertype', cc.supertype,
                'pokemon_type', cc.pokemon_type,
                'hp', cc.hp
            )) AS snapshot
        FROM deck_cards dc
        JOIN cards ca ON ca.id = dc.card_id
        JOIN card_catalog cc ON cc.id = ca.catalog_id
        GROUP BY dc.deck_id
    """


def upgrade() -> None:
    op.add_column("combats", sa.Column("deck_a_snapshot", sa.JSON(), nullable=True))
    op.add_column("combats", sa.Column("deck_b_snapshot", sa.JSON(), nullable=True))

    op.execute(f"""
        UPDATE combats c
        SET deck_a_snapshot = sub.snapshot
        FROM ({_snapshot_select()}) sub
        WHERE sub.deck_id = c.deck_a_id
        """)
    op.execute(f"""
        UPDATE combats c
        SET deck_b_snapshot = sub.snapshot
        FROM ({_snapshot_select()}) sub
        WHERE sub.deck_id = c.deck_b_id
        """)
    # Decks with no cards have no deck_cards rows, so the join above leaves
    # them unmatched - treat those as an explicit empty deck.
    op.execute(
        "UPDATE combats SET deck_a_snapshot = '[]' WHERE deck_a_snapshot IS NULL"
    )
    op.execute(
        "UPDATE combats SET deck_b_snapshot = '[]' WHERE deck_b_snapshot IS NULL"
    )

    op.alter_column("combats", "deck_a_snapshot", nullable=False)
    op.alter_column("combats", "deck_b_snapshot", nullable=False)


def downgrade() -> None:
    op.drop_column("combats", "deck_b_snapshot")
    op.drop_column("combats", "deck_a_snapshot")
