"""add deck upgrade drafts

Adds deck_upgrade_drafts and deck_upgrade_draft_cards, backing the "Deck
Upgrade Drafts" feature (see documentation/features.md and
documentation/data-model.md's `deck_upgrade_drafts`/
`deck_upgrade_draft_cards`) -- named, persisted "what if" diffs against a
Normal deck's current cards.

Revision ID: c2d3e4f5a6b7
Revises: b1c2d3e4f5a6
Create Date: 2026-07-24 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2d3e4f5a6b7"
down_revision: str | Sequence[str] | None = "b1c2d3e4f5a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "deck_upgrade_drafts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "deck_id",
            sa.Integer(),
            sa.ForeignKey("decks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("deck_id", "name"),
    )

    op.create_table(
        "deck_upgrade_draft_cards",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "draft_id",
            sa.Integer(),
            sa.ForeignKey("deck_upgrade_drafts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "catalog_id",
            sa.Integer(),
            sa.ForeignKey("card_catalog.id"),
            nullable=False,
        ),
        sa.Column("quantity_delta", sa.Integer(), nullable=False),
        sa.UniqueConstraint("draft_id", "catalog_id"),
    )


def downgrade() -> None:
    op.drop_table("deck_upgrade_draft_cards")
    op.drop_table("deck_upgrade_drafts")
