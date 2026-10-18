"""enforce NOT NULL + composite unique on cards/decks/collection_history user_id

Part 2 of the multi-user migration (see revision a3b4c5d6e7f8 and
documentation/decisions.md's "Multi-user Data Ownership"). Locks in what
part 1 deliberately left open: `user_id` becomes NOT NULL on `cards`,
`decks`, and `collection_history`, and the real composite uniqueness is
added (`(user_id, catalog_id)` on `cards`, `(user_id, name)` on `decks`).

Only safe to run once every environment's existing rows have been backfilled
via `scripts/list_users.py` + `scripts/assign_owner.py` -- this migration
will fail loudly (NOT NULL violation) on any environment where that manual
step was skipped, which is the intended guard rail.

Revision ID: b4c5d6e7f8a9
Revises: a3b4c5d6e7f8
Create Date: 2026-07-22 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4c5d6e7f8a9"
down_revision: str | Sequence[str] | None = "a3b4c5d6e7f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("cards", "user_id", nullable=False)
    op.alter_column("decks", "user_id", nullable=False)
    op.alter_column("collection_history", "user_id", nullable=False)

    op.create_unique_constraint(
        "cards_user_id_catalog_id_key", "cards", ["user_id", "catalog_id"]
    )
    op.create_unique_constraint("decks_user_id_name_key", "decks", ["user_id", "name"])


def downgrade() -> None:
    op.drop_constraint("decks_user_id_name_key", "decks", type_="unique")
    op.drop_constraint("cards_user_id_catalog_id_key", "cards", type_="unique")

    op.alter_column("collection_history", "user_id", nullable=True)
    op.alter_column("decks", "user_id", nullable=True)
    op.alter_column("cards", "user_id", nullable=True)
