"""add users shadow table, switch combats.player_a/player_b to FKs

`users` is a local shadow of auth-service accounts, lazily get-or-created
from X-User-Id/X-User-Email on first authenticated request (mirroring
site/backend/auth.py::_provision_user) - not auth itself, just an FK target
for "which registered user played this deck" - see
documentation/data-model.md's `users`/`combats` entries and
documentation/decisions.md's "Authentication" entry.

Existing `combats` rows predate this and store free-text player names that
can't be reliably matched to a real account, so they're dropped rather than
migrated - this feature has no rows anywhere but local dev at this point.

Revision ID: e6f7a8b9c0d1
Revises: d4e5f6a7b8c9
Create Date: 2026-07-10 00:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6f7a8b9c0d1"
down_revision: str | Sequence[str] | None = "d4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
        ),
    )

    op.execute("DELETE FROM combats")

    op.drop_column("combats", "player_a")
    op.drop_column("combats", "player_b")
    op.add_column(
        "combats",
        sa.Column(
            "player_a_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False
        ),
    )
    op.add_column(
        "combats",
        sa.Column(
            "player_b_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_column("combats", "player_b_id")
    op.drop_column("combats", "player_a_id")
    op.add_column("combats", sa.Column("player_b", sa.Text(), nullable=False))
    op.add_column("combats", sa.Column("player_a", sa.Text(), nullable=False))
    op.drop_table("users")
