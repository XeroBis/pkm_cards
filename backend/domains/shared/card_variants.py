"""Shared helpers for computing a Card's totals across its
CardVariantQuantity rows -- see documentation/data-model.md's
"Computed Values" (Total quantity). Kept as plain
Python helpers over an already-loaded `card.variant_quantities` relationship
rather than a SQL aggregate, mirroring how `cards.quantity` used to just be
read directly.

Also home to the print-variant validation helpers shared by routers/cards.py
and routers/decks.py (both need to check a `variant_type` against a catalog
card's actual `card_catalog_variants` rows) -- promoted here rather than
duplicated once decks.py needed the same check, see
documentation/data-model.md's "Variant-aware deck allocation"."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from domains.shared import models
from domains.shared.variant_order import (  # noqa: F401 -- re-exported
    ALL_VARIANT_TYPES,
    BALL_VARIANTS,
    STANDARD_VARIANTS,
)


def total_quantity(card: models.Card) -> int:
    return sum(vq.quantity for vq in card.variant_quantities)


def valid_variant_types(db: Session, catalog_id: int) -> set[str]:
    rows = (
        db.query(models.CardCatalogVariant.variant_type)
        .filter(models.CardCatalogVariant.card_catalog_id == catalog_id)
        .all()
    )
    return {r[0] for r in rows}


def check_variant_type(db: Session, catalog_id: int, variant_type: str) -> None:
    if variant_type not in valid_variant_types(db, catalog_id):
        raise HTTPException(
            status_code=400,
            detail=f'"{variant_type}" is not a print variant of this card',
        )
