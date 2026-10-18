"""add card_catalog search/filter indexes

Speeds up the Browse page's GET /api/catalog: a pg_trgm GIN index on the
same punctuation-stripped name expression the name search filters on
(`_stripped_name_column()` in routers/catalog.py), so the leading-wildcard
ILIKE search can use an index instead of a full table scan, plus plain
btree indexes on rarity/supertype/trainer_type/pokemon_type/hp, which
previously had none -- see documentation/decisions.md's "Card Catalog
Search Indexing" entry.

Revision ID: c67064c9a208
Revises: fe4dc2be8833
Create Date: 2026-07-30 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c67064c9a208"
down_revision: str | Sequence[str] | None = "fe4dc2be8833"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE INDEX ix_card_catalog_stripped_name_trgm ON card_catalog "
        "USING gin ((replace(replace(replace(replace(name, '’', ''), "
        "'''', ''), '.', ''), ':', '')) gin_trgm_ops)"
    )
    op.create_index(
        op.f("ix_card_catalog_rarity"), "card_catalog", ["rarity"], unique=False
    )
    op.create_index(
        op.f("ix_card_catalog_supertype"), "card_catalog", ["supertype"], unique=False
    )
    op.create_index(
        op.f("ix_card_catalog_trainer_type"),
        "card_catalog",
        ["trainer_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_card_catalog_pokemon_type"),
        "card_catalog",
        ["pokemon_type"],
        unique=False,
    )
    op.create_index(op.f("ix_card_catalog_hp"), "card_catalog", ["hp"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_card_catalog_hp"), table_name="card_catalog")
    op.drop_index(op.f("ix_card_catalog_pokemon_type"), table_name="card_catalog")
    op.drop_index(op.f("ix_card_catalog_trainer_type"), table_name="card_catalog")
    op.drop_index(op.f("ix_card_catalog_supertype"), table_name="card_catalog")
    op.drop_index(op.f("ix_card_catalog_rarity"), table_name="card_catalog")
    op.drop_index("ix_card_catalog_stripped_name_trgm", table_name="card_catalog")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
