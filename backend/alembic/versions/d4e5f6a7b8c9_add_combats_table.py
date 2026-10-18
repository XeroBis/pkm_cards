"""add combats table

Logs the result of a game played between two decks: which deck/player was on
each side, who won, and the loser's leftover prize-card score (0-6, standard
Pokemon TCG prize count) - see documentation/data-model.md's `combats` entry.
Not linked to deck_cards/availability, purely a results log.

Revision ID: d4e5f6a7b8c9
Revises: 612df6b5f677
Create Date: 2026-07-10 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4e5f6a7b8c9"
down_revision: str | Sequence[str] | None = "612df6b5f677"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "combats",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "deck_a_id",
            sa.Integer(),
            sa.ForeignKey("decks.id"),
            nullable=False,
        ),
        sa.Column("player_a", sa.Text(), nullable=False),
        sa.Column(
            "deck_b_id",
            sa.Integer(),
            sa.ForeignKey("decks.id"),
            nullable=False,
        ),
        sa.Column("player_b", sa.Text(), nullable=False),
        sa.Column("winner", sa.Text(), nullable=False),
        sa.Column("loser_score", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
        ),
    )
    op.create_check_constraint("ck_combats_winner", "combats", "winner IN ('a', 'b')")
    op.create_check_constraint(
        "ck_combats_loser_score", "combats", "loser_score >= 0 AND loser_score <= 6"
    )


def downgrade() -> None:
    op.drop_table("combats")
