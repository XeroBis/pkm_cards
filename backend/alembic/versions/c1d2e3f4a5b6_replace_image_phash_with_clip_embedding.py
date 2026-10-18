"""replace image_phash(_fr) with CLIP image_embedding(_fr) on card_catalog

Revision ID: c1d2e3f4a5b6
Revises: 46bba2d1648e
Create Date: 2026-09-15 16:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1d2e3f4a5b6"
down_revision: str | Sequence[str] | None = "46bba2d1648e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_column("card_catalog", "image_phash")
    op.drop_column("card_catalog", "image_phash_fr")
    op.add_column(
        "card_catalog",
        sa.Column("image_embedding", postgresql.ARRAY(sa.Float()), nullable=True),
    )
    op.add_column(
        "card_catalog",
        sa.Column("image_embedding_fr", postgresql.ARRAY(sa.Float()), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("card_catalog", "image_embedding_fr")
    op.drop_column("card_catalog", "image_embedding")
    op.add_column("card_catalog", sa.Column("image_phash", sa.Text(), nullable=True))
    op.add_column("card_catalog", sa.Column("image_phash_fr", sa.Text(), nullable=True))
