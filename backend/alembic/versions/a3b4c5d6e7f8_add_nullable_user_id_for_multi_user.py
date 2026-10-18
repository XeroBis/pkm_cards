"""add nullable user_id to cards/decks/collection_history for multi-user

Part 1 of splitting collections/decks into per-user data (see
documentation/decisions.md's "Multi-user Data Ownership"). Adds `user_id` as
a nullable FK on `cards`, `decks`, and `collection_history`, and drops the
old single-column uniqueness on `cards.catalog_id` / `decks.name` (which
assumed one global collection/deck namespace and would otherwise block two
different users from owning the same catalog card or naming a deck the same
thing).

Deliberately does NOT backfill `user_id` or enforce NOT NULL / the new
composite uniqueness (`(user_id, catalog_id)`, `(user_id, name)`) here -
existing rows are backfilled manually per-environment via
`scripts/list_users.py` + `scripts/assign_owner.py` (since the target owner
id isn't the same across environments), and a later follow-up migration
locks in NOT NULL + the composite unique constraints once every environment
has been backfilled.

Revision ID: a3b4c5d6e7f8
Revises: e7f8a9b0c1d2
Create Date: 2026-07-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3b4c5d6e7f8"
down_revision: str | Sequence[str] | None = "e7f8a9b0c1d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE cards DROP CONSTRAINT IF EXISTS cards_catalog_id_key")
    op.execute("ALTER TABLE decks DROP CONSTRAINT IF EXISTS decks_name_key")

    op.add_column(
        "cards",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.add_column(
        "decks",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.add_column(
        "collection_history",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("collection_history", "user_id")
    op.drop_column("decks", "user_id")
    op.drop_column("cards", "user_id")

    op.create_unique_constraint("decks_name_key", "decks", ["name"])
    op.create_unique_constraint("cards_catalog_id_key", "cards", ["catalog_id"])
