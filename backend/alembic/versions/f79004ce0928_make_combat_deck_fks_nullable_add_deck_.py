"""make combat deck fks nullable, add deck name snapshots

Revision ID: f79004ce0928
Revises: 426be5b45841
Create Date: 2026-08-19 20:34:44.750437

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f79004ce0928"
down_revision: str | Sequence[str] | None = "426be5b45841"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "combats", sa.Column("deck_a_name_snapshot", sa.Text(), nullable=True)
    )
    op.add_column(
        "combats", sa.Column("deck_b_name_snapshot", sa.Text(), nullable=True)
    )

    # Backfill from the live deck names -- at this point every existing
    # combats row's deck_a_id/deck_b_id still references a real decks row
    # (that's the whole point of this migration: it was previously impossible
    # to delete a deck referenced by a combat without either an integrity
    # error or, via "Delete all decks", the combat row being deleted outright).
    op.execute("""
        UPDATE combats
        SET deck_a_name_snapshot = decks.name
        FROM decks
        WHERE decks.id = combats.deck_a_id
        """)
    op.execute("""
        UPDATE combats
        SET deck_b_name_snapshot = decks.name
        FROM decks
        WHERE decks.id = combats.deck_b_id
        """)

    op.alter_column(
        "combats", "deck_a_name_snapshot", existing_type=sa.Text(), nullable=False
    )
    op.alter_column(
        "combats", "deck_b_name_snapshot", existing_type=sa.Text(), nullable=False
    )

    op.alter_column("combats", "deck_a_id", existing_type=sa.INTEGER(), nullable=True)
    op.alter_column("combats", "deck_b_id", existing_type=sa.INTEGER(), nullable=True)
    op.drop_constraint(op.f("combats_deck_a_id_fkey"), "combats", type_="foreignkey")
    op.drop_constraint(op.f("combats_deck_b_id_fkey"), "combats", type_="foreignkey")
    op.create_foreign_key(
        None, "combats", "decks", ["deck_a_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        None, "combats", "decks", ["deck_b_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("combats_deck_a_id_fkey"), "combats", type_="foreignkey")
    op.drop_constraint(op.f("combats_deck_b_id_fkey"), "combats", type_="foreignkey")
    op.create_foreign_key(
        op.f("combats_deck_a_id_fkey"), "combats", "decks", ["deck_a_id"], ["id"]
    )
    op.create_foreign_key(
        op.f("combats_deck_b_id_fkey"), "combats", "decks", ["deck_b_id"], ["id"]
    )
    op.alter_column("combats", "deck_a_id", existing_type=sa.INTEGER(), nullable=False)
    op.alter_column("combats", "deck_b_id", existing_type=sa.INTEGER(), nullable=False)
    op.drop_column("combats", "deck_b_name_snapshot")
    op.drop_column("combats", "deck_a_name_snapshot")
