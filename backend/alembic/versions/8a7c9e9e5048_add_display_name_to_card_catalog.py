"""add display_name to card_catalog

Persists what used to be a per-request Python computation: browse_catalog()
(routers/catalog.py) used to fetch *every* row matching the current filters
with no LIMIT whenever the requesting user's language was French, sort them
all in Python via translations.display_name_for(), then re-query the page's
IDs -- an O(n) full-table fetch+sort on every French-locale Browse request.
display_name is now precomputed (translations.reload(), see
catalog_refresh/translations.py) so French sort/pagination can run in SQL
like the English path already does, ordered by this indexed column instead.

Backfilled to `name` here; the app's startup translations.reload() call
(main.py) corrects any rows with a French name on next boot, so this
migration doesn't need to duplicate that in-memory lookup.

Revision ID: 8a7c9e9e5048
Revises: c67064c9a208
Create Date: 2026-07-30 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8a7c9e9e5048"
down_revision: str | Sequence[str] | None = "c67064c9a208"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("card_catalog", sa.Column("display_name", sa.Text(), nullable=True))
    op.execute("UPDATE card_catalog SET display_name = name")
    op.alter_column("card_catalog", "display_name", nullable=False)
    op.create_index(
        op.f("ix_card_catalog_display_name"),
        "card_catalog",
        ["display_name"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_card_catalog_display_name"), table_name="card_catalog")
    op.drop_column("card_catalog", "display_name")
