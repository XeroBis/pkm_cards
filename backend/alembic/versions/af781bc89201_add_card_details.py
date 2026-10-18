"""Store bilingual card details from TCGdex."""

import sqlalchemy as sa

from alembic import op

revision = "af781bc89201"
down_revision = "c36cce647ab4"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("card_catalog", sa.Column("details", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("card_catalog", "details")
