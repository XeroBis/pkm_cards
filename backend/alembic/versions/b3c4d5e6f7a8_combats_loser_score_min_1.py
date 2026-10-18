"""combats.loser_score minimum changes from 0 to 1

A loser who also took all 6 prizes isn't a representable game state in this
app's model (see documentation/data-model.md's `combats` entry) - the form
now defaults loser_score to 1 and won't go lower.

Revision ID: b3c4d5e6f7a8
Revises: a2b3c4d5e6f7
Create Date: 2026-07-10 03:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b3c4d5e6f7a8"
down_revision: str | Sequence[str] | None = "a2b3c4d5e6f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_combats_loser_score", "combats", type_="check")
    op.create_check_constraint(
        "ck_combats_loser_score", "combats", "loser_score >= 1 AND loser_score <= 6"
    )


def downgrade() -> None:
    op.drop_constraint("ck_combats_loser_score", "combats", type_="check")
    op.create_check_constraint(
        "ck_combats_loser_score", "combats", "loser_score >= 0 AND loser_score <= 6"
    )
