"""add source, description, sets to purchases

Adds "source" (where it was bought, e.g. Leboncoin/Vinted/Cardmarket --
free text, no fixed lookup table), "description" (free text notes), and
"sets" (TEXT[] of set_code the purchased card(s) belong to, can be empty)
to the purchases table ("What I Paid"). See documentation/data-model.md's
`purchases` entry.

Revision ID: 28234b7dafe4
Revises: 10f80f9dfdde
Create Date: 2026-08-08 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "28234b7dafe4"
down_revision: str | Sequence[str] | None = "10f80f9dfdde"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("purchases", sa.Column("source", sa.Text(), nullable=True))
    op.add_column("purchases", sa.Column("description", sa.Text(), nullable=True))
    op.add_column(
        "purchases",
        sa.Column(
            "sets",
            ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )


def downgrade() -> None:
    op.drop_column("purchases", "sets")
    op.drop_column("purchases", "description")
    op.drop_column("purchases", "source")
