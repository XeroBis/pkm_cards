"""add pseudo to users

Optional display name a user can set for themselves, shown instead of their
email in the Combat Log (see documentation/data-model.md's `users` entry) -
mirrors site's identical `users.pseudo` column, local to this app only.

Revision ID: a2b3c4d5e6f7
Revises: f7a8b9c0d1e2
Create Date: 2026-07-10 02:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a2b3c4d5e6f7"
down_revision: str | Sequence[str] | None = "f7a8b9c0d1e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("pseudo", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "pseudo")
