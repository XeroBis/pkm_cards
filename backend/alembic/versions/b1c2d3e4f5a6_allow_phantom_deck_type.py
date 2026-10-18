"""allow 'phantom' in decks.deck_type check constraint

decks.deck_type has had a DB-level CHECK constraint (ck_decks_deck_type)
restricting it to 'normal'/'wdc' since 612df6b5f677 -- that constraint isn't
mirrored in the SQLAlchemy model (models.py declares deck_type as a plain
Text column with no CheckConstraint), so the phantom deck support added in
97656d2ad96b missed it entirely and creating a phantom deck 500s at the DB
level. See documentation/data-model.md's `decks.deck_type` row.

Revision ID: b1c2d3e4f5a6
Revises: 97656d2ad96b
Create Date: 2026-07-23 21:05:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b1c2d3e4f5a6"
down_revision: str | Sequence[str] | None = "97656d2ad96b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_decks_deck_type", "decks", type_="check")
    op.create_check_constraint(
        "ck_decks_deck_type", "decks", "deck_type IN ('normal', 'wdc', 'phantom')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_decks_deck_type", "decks", type_="check")
    op.create_check_constraint(
        "ck_decks_deck_type", "decks", "deck_type IN ('normal', 'wdc')"
    )
