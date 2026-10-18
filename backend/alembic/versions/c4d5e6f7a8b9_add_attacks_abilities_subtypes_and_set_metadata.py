"""add attacks, abilities, subtypes and set metadata to card catalog

Revision ID: c4d5e6f7a8b9
Revises: b3c4d5e6f7a8
Create Date: 2026-07-12 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4d5e6f7a8b9"
down_revision: str | Sequence[str] | None = "b3c4d5e6f7a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("card_catalog", sa.Column("evolves_from", sa.Text(), nullable=True))
    op.add_column("card_catalog", sa.Column("illustrator", sa.Text(), nullable=True))
    op.add_column("card_catalog", sa.Column("series", sa.Text(), nullable=True))
    op.add_column("card_catalog", sa.Column("card_count", sa.Integer(), nullable=True))
    op.add_column("card_catalog", sa.Column("release_date", sa.Date(), nullable=True))
    op.add_column(
        "card_catalog", sa.Column("regulation_mark", sa.Text(), nullable=True)
    )

    op.create_table(
        "card_subtypes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("catalog_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["catalog_id"], ["card_catalog.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("catalog_id", "name"),
    )
    op.create_index(
        op.f("ix_card_subtypes_name"), "card_subtypes", ["name"], unique=False
    )

    op.create_table(
        "card_attacks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("catalog_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("cost", sa.Text(), nullable=True),
        sa.Column("damage", sa.Text(), nullable=True),
        sa.Column("effect_text", sa.Text(), nullable=True),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["catalog_id"], ["card_catalog.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_card_attacks_name"), "card_attacks", ["name"], unique=False
    )

    op.create_table(
        "card_abilities",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("catalog_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("effect_text", sa.Text(), nullable=True),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["catalog_id"], ["card_catalog.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_card_abilities_name"), "card_abilities", ["name"], unique=False
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_card_abilities_name"), table_name="card_abilities")
    op.drop_table("card_abilities")

    op.drop_index(op.f("ix_card_attacks_name"), table_name="card_attacks")
    op.drop_table("card_attacks")

    op.drop_index(op.f("ix_card_subtypes_name"), table_name="card_subtypes")
    op.drop_table("card_subtypes")

    op.drop_column("card_catalog", "regulation_mark")
    op.drop_column("card_catalog", "release_date")
    op.drop_column("card_catalog", "card_count")
    op.drop_column("card_catalog", "series")
    op.drop_column("card_catalog", "illustrator")
    op.drop_column("card_catalog", "evolves_from")
