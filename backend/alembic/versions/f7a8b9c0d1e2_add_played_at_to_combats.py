"""add played_at to combats

`played_at` is when the game was actually played, editable by the user
(unlike `created_at`, which is pure row-insert bookkeeping like every other
`created_at` in this app) - see documentation/data-model.md's `combats`
entry. Combats are listed ordered by `played_at`, not `created_at`.

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-07-10 01:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7a8b9c0d1e2"
down_revision: str | Sequence[str] | None = "e6f7a8b9c0d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "combats",
        sa.Column(
            "played_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    op.drop_column("combats", "played_at")
