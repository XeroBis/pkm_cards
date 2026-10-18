import json
import logging

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from core.auth import get_current_user, require_auth
from core.database import get_db
from domains.catalog import search as catalog_search
from domains.catalog.refresh.name_normalize import to_catalog_style
from domains.decks import router as decks_router
from domains.shared import card_variants, models, schemas
from domains.shared.image_lang import (
    resolve_display_name,
    resolve_image_path,
    resolve_set_name,
)
from domains.shared.variant_order import variant_sort_key

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/cards", tags=["cards"], dependencies=[Depends(require_auth)]
)


def _log_history(
    db: Session,
    user_id: int,
    catalog_id: int,
    variant_type: str,
    action: str,
    source: str,
    old_quantity: int | None,
    new_quantity: int | None,
) -> None:
    db.add(
        models.CollectionHistory(
            user_id=user_id,
            catalog_id=catalog_id,
            variant_type=variant_type,
            action=action,
            source=source,
            old_quantity=old_quantity,
            new_quantity=new_quantity,
        )
    )


def _get_owned_card_or_404(db: Session, card_id: int, user_id: int) -> models.Card:
    card = db.get(models.Card, card_id)
    if not card or card.user_id != user_id:
        raise HTTPException(status_code=404, detail="Card not found")
    return card


def _allocated_for(db: Session, card_id: int) -> int:
    return (
        db.query(func.coalesce(func.sum(models.DeckCard.quantity_in_deck), 0))
        .filter(models.DeckCard.card_id == card_id)
        .scalar()
    )


def _decks_for(db: Session, card_id: int) -> list[schemas.CardDeckUsage]:
    rows = (
        db.query(models.DeckCard, models.Deck)
        .join(models.Deck, models.DeckCard.deck_id == models.Deck.id)
        .filter(models.DeckCard.card_id == card_id)
        .all()
    )
    return [
        schemas.CardDeckUsage(
            deck_id=deck.id,
            deck_name=deck.name,
            quantity_in_deck=deck_card.quantity_in_deck,
        )
        for deck_card, deck in rows
    ]


def _allocated_variant_map(
    db: Session, card_ids: list[int]
) -> dict[int, dict[str, int]]:
    if not card_ids:
        return {}
    rows = (
        db.query(
            models.DeckCard.card_id,
            models.DeckCard.variant_type,
            func.sum(models.DeckCard.quantity_in_deck),
        )
        .filter(models.DeckCard.card_id.in_(card_ids))
        .group_by(models.DeckCard.card_id, models.DeckCard.variant_type)
        .all()
    )
    allocated: dict[int, dict[str, int]] = {}
    for card_id, variant_type, total in rows:
        allocated.setdefault(card_id, {})[variant_type] = total
    return allocated


def _decks_map(
    db: Session, card_ids: list[int]
) -> dict[int, list[schemas.CardDeckUsage]]:
    if not card_ids:
        return {}
    rows = (
        db.query(models.DeckCard, models.Deck)
        .join(models.Deck, models.DeckCard.deck_id == models.Deck.id)
        .filter(models.DeckCard.card_id.in_(card_ids))
        .all()
    )
    result: dict[int, list[schemas.CardDeckUsage]] = {}
    for deck_card, deck in rows:
        result.setdefault(deck_card.card_id, []).append(
            schemas.CardDeckUsage(
                deck_id=deck.id,
                deck_name=deck.name,
                quantity_in_deck=deck_card.quantity_in_deck,
            )
        )
    return result


_valid_variant_types = card_variants.valid_variant_types
_check_variant_type = card_variants.check_variant_type


def _variant_out_with_images(
    vq: models.CardVariantQuantity, catalog_card: models.CardCatalog
) -> schemas.CardVariantOut:
    """CardVariantQuantity (ownership) has no image of its own -- the scan
    lives on the sibling card_catalog_variants row for the same variant_type,
    downloaded by catalog_refresh/image_scraper.py. Standard has none (it
    reuses the catalog card's own image_path, resolved separately as
    CardOut.image_path)."""
    out = schemas.CardVariantOut.model_validate(vq)
    catalog_variant = next(
        (v for v in catalog_card.variants if v.variant_type == vq.variant_type), None
    )
    if catalog_variant:
        out.image_path_fr = catalog_variant.image_path_fr
        out.image_path_us = catalog_variant.image_path_us
    return out


def _to_cards_out(
    db: Session, cards: list[models.Card], language: str | None = None
) -> list[schemas.CardOut]:
    """Batched equivalent of calling `_to_card_out` per card -- computes
    `allocated`/`decks` for every card in two grouped queries instead of two
    per card, avoiding the N+1 that a per-card lookup causes on the
    Collection page (see the "fix Browse N+1 query" precedent in
    routers/catalog.py). `image_path` is resolved to the viewer's language
    (image_lang.py) -- CardOut is a display response, never round-tripped as
    an import identifier (CollectionExportItem is the separate schema used
    for that -- see its own construction below, deliberately untouched)."""
    card_ids = [c.id for c in cards]
    allocated_variants = _allocated_variant_map(db, card_ids)
    allocated_map = {
        card_id: sum(quantities.values())
        for card_id, quantities in allocated_variants.items()
    }
    decks_map = _decks_map(db, card_ids)
    return [
        schemas.CardOut(
            id=card.id,
            catalog_id=card.catalog_id,
            variants=[
                _variant_out_with_images(vq, card.catalog_card)
                for vq in card.variant_quantities
            ],
            quantity=card_variants.total_quantity(card),
            created_at=card.created_at,
            name=resolve_display_name(card.catalog_card, language),
            set_name=resolve_set_name(card.catalog_card, language),
            set_code=card.catalog_card.set_code,
            card_number=card.catalog_card.card_number,
            image_path=resolve_image_path(card.catalog_card, language),
            supertype=card.catalog_card.supertype,
            rarity=card.catalog_card.rarity,
            series=card.catalog_card.series,
            card_count=card.catalog_card.card_count,
            release_date=card.catalog_card.release_date,
            allocated=allocated_map.get(card.id, 0),
            allocated_variants=allocated_variants.get(card.id, {}),
            available=card_variants.total_quantity(card)
            - allocated_map.get(card.id, 0),
            decks=decks_map.get(card.id, []),
        )
        for card in cards
    ]


def _to_card_out(
    db: Session, card: models.Card, language: str | None = None
) -> schemas.CardOut:
    return _to_cards_out(db, [card], language)[0]


@router.get("", response_model=list[schemas.CardOut])
def list_cards(
    set_code: str | None = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    query = (
        db.query(models.Card)
        .join(models.CardCatalog)
        .options(
            joinedload(models.Card.catalog_card).selectinload(
                models.CardCatalog.variants
            ),
            selectinload(models.Card.variant_quantities),
        )
        .filter(models.Card.user_id == current_user.id)
    )
    if set_code:
        query = query.filter(models.CardCatalog.set_code == set_code)
    return _to_cards_out(db, query.all(), current_user.language)


@router.get("/filter-options", response_model=schemas.CardFilterOptions)
def card_filter_options(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Distinct values for the Collection page's filter dropdowns (sets,
    types, rarities, owned variants) -- computed over the user's whole
    collection, never narrowed by whatever filters GET /api/cards/search is
    currently applying (see schemas.CardFilterOptions), same as the old
    client-side computed getters this replaces (collection.component.ts's
    `sets`/`trainerTypes`/`pokemonTypes`/`rarities`/`ownedVariantTypes`)."""
    owned = (
        db.query(models.CardCatalog)
        .join(models.Card, models.Card.catalog_id == models.CardCatalog.id)
        .filter(models.Card.user_id == current_user.id)
    )
    sets = (
        owned.with_entities(models.CardCatalog.set_code, models.CardCatalog.set_name)
        .distinct()
        .all()
    )
    rarities = (
        owned.with_entities(models.CardCatalog.rarity)
        .filter(models.CardCatalog.rarity.isnot(None))
        .distinct()
        .all()
    )
    owned_variant_types = (
        db.query(models.CardVariantQuantity.variant_type)
        .join(models.Card, models.Card.id == models.CardVariantQuantity.card_id)
        .filter(
            models.Card.user_id == current_user.id,
            models.CardVariantQuantity.variant_type != "standard",
            models.CardVariantQuantity.quantity > 0,
        )
        .distinct()
        .all()
    )
    return schemas.CardFilterOptions(
        sets=sorted(
            (schemas.SetOption(set_code=c, set_name=n) for c, n in sets),
            key=lambda s: s.set_name,
        ),
        rarities=sorted(r for (r,) in rarities),
        owned_variant_types=sorted(
            (v for (v,) in owned_variant_types), key=variant_sort_key
        ),
    )


@router.get("/search", response_model=schemas.CardPage)
def search_cards(
    search: str | None = Query(
        default=None,
        description="Partial, case-insensitive name match, same `^`/`$` "
        "anchor syntax as GET /api/catalog (see catalog_search.order_by).",
    ),
    set_code: str | None = Query(default=None),
    set_name: str | None = Query(
        default=None,
        description="Partial, case-insensitive match on card_catalog.set_name "
        "-- the Set text filter, ignored when set_code is also set (same "
        "convention as Browse, see catalog.browse_catalog).",
    ),
    supertype: list[str] | None = Query(
        default=None,
        description="Repeated for multi-select: Pokémon, Trainer, Energy",
    ),
    rarity: list[str] | None = Query(
        default=None,
        description="Repeated for multi-select, exact match on raw "
        "card_catalog.rarity. The frontend expands a selected rarity "
        "*category* (rarity-category.util.ts's rawRaritiesForCategory) into "
        "its raw members before sending this, same convention as Browse.",
    ),
    available: str | None = Query(
        default=None,
        description="'available' (available > 0) or 'unavailable' "
        "(available <= 0) -- unique to the Collection page.",
    ),
    card_number: str | None = Query(default=None),
    variant_type: list[str] | None = Query(
        default=None,
        description="Repeated for multi-select. Ownership-based (matches a "
        "card if it has an owned card_variant_quantities row, quantity > 0, "
        "of this type) -- unlike Browse's catalog-existence variant filter.",
    ),
    sort: str = Query(
        default="name_asc",
        description=f"One of: {', '.join(catalog_search.SORT_OPTIONS)}",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Server-side filter/sort/paginate equivalent of the Collection page's
    old client-side pass over the whole collection -- see data-model.md's
    "Computed Values" note on GET /api/cards/search. Reuses the exact
    search/sort logic GET /api/catalog already runs (catalog_search.py),
    since a card must match the same way whether browsing the catalog or
    searching what's already owned."""
    owned_qty_sq = (
        db.query(
            models.CardVariantQuantity.card_id.label("card_id"),
            func.sum(models.CardVariantQuantity.quantity).label("qty"),
        )
        .group_by(models.CardVariantQuantity.card_id)
        .subquery()
    )
    allocated_sq = (
        db.query(
            models.DeckCard.card_id.label("card_id"),
            func.sum(models.DeckCard.quantity_in_deck).label("alloc"),
        )
        .group_by(models.DeckCard.card_id)
        .subquery()
    )
    available_expr = func.coalesce(owned_qty_sq.c.qty, 0) - func.coalesce(
        allocated_sq.c.alloc, 0
    )

    query = (
        db.query(models.Card)
        .join(models.CardCatalog, models.Card.catalog_id == models.CardCatalog.id)
        .outerjoin(owned_qty_sq, owned_qty_sq.c.card_id == models.Card.id)
        .outerjoin(allocated_sq, allocated_sq.c.card_id == models.Card.id)
        .filter(models.Card.user_id == current_user.id)
    )

    if search:
        starts_with = search.startswith("^")
        ends_with = search.endswith("$")
        unanchored_search = search
        if starts_with:
            unanchored_search = unanchored_search[1:]
        if ends_with:
            unanchored_search = unanchored_search[:-1]

        def _anchored_pattern(term: str) -> str:
            return ("" if starts_with else "%") + term + ("" if ends_with else "%")

        normalized_name = catalog_search.stripped_name_column()
        normalized_display_name = catalog_search.stripped_display_name_column()
        normalized_search = to_catalog_style(unanchored_search)
        pattern = _anchored_pattern(normalized_search)
        query = query.filter(
            or_(
                normalized_name.ilike(pattern),
                normalized_display_name.ilike(pattern),
            )
        )
    if set_code:
        query = query.filter(models.CardCatalog.set_code == set_code)
    elif set_name:
        query = query.filter(models.CardCatalog.set_name.ilike(f"%{set_name}%"))
    if supertype:
        query = query.filter(models.CardCatalog.supertype.in_(supertype))
    if rarity:
        query = query.filter(models.CardCatalog.rarity.in_(rarity))
    if card_number:
        query = query.filter(models.CardCatalog.card_number.ilike(f"%{card_number}%"))
    if variant_type:
        query = query.filter(
            models.Card.id.in_(
                db.query(models.CardVariantQuantity.card_id).filter(
                    models.CardVariantQuantity.variant_type.in_(variant_type),
                    models.CardVariantQuantity.quantity > 0,
                )
            )
        )
    if available == "available":
        query = query.filter(available_expr > 0)
    elif available == "unavailable":
        query = query.filter(available_expr <= 0)

    name_column = (
        models.CardCatalog.display_name
        if current_user.language == "fr"
        else models.CardCatalog.name
    )
    order = catalog_search.order_by(sort, name_column=name_column)

    # Same window-function trick as GET /api/catalog: total row count and
    # total owned quantity across the whole filtered set (not just this
    # page) ride along with the page query itself, since owned_qty_sq/
    # allocated_sq are already one row per card (grouped), so the join adds
    # no fanout for the window to double-count over.
    rows = (
        query.options(
            joinedload(models.Card.catalog_card).selectinload(
                models.CardCatalog.variants
            ),
            selectinload(models.Card.variant_quantities),
        )
        .add_columns(
            func.count().over().label("total"),
            func.sum(func.coalesce(owned_qty_sq.c.qty, 0))
            .over()
            .label("total_quantity"),
        )
        .order_by(*order)
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    if rows:
        total = rows[0].total
        total_quantity = rows[0].total_quantity or 0
    else:
        total = query.count()
        total_quantity = (
            db.query(func.coalesce(func.sum(models.CardVariantQuantity.quantity), 0))
            .filter(
                models.CardVariantQuantity.card_id.in_(
                    query.with_entities(models.Card.id)
                )
            )
            .scalar()
        )
    collection_total_quantity = (
        db.query(func.coalesce(func.sum(models.CardVariantQuantity.quantity), 0))
        .join(models.Card, models.Card.id == models.CardVariantQuantity.card_id)
        .filter(models.Card.user_id == current_user.id)
        .scalar()
    )

    items = _to_cards_out(db, [row[0] for row in rows], current_user.language)
    return schemas.CardPage(
        total=total,
        page=page,
        page_size=page_size,
        total_quantity=total_quantity,
        collection_total_quantity=collection_total_quantity,
        items=items,
    )


def _get_or_create_card(db: Session, user_id: int, catalog_id: int) -> models.Card:
    card = (
        db.query(models.Card)
        .filter(models.Card.user_id == user_id, models.Card.catalog_id == catalog_id)
        .first()
    )
    if not card:
        card = models.Card(user_id=user_id, catalog_id=catalog_id)
        db.add(card)
        db.flush()
    return card


def _add_variant_quantity(
    db: Session,
    card: models.Card,
    user_id: int,
    variant_type: str,
    quantity_delta: int,
    source: str,
) -> None:
    """Adds to (creating if needed) one variant row's quantity, logging a
    single collection_history row for it -- see documentation/data-model.md's
    `card_variant_quantities`/`collection_history` Action semantics."""
    vq = (
        db.query(models.CardVariantQuantity)
        .filter(
            models.CardVariantQuantity.card_id == card.id,
            models.CardVariantQuantity.variant_type == variant_type,
        )
        .first()
    )
    if vq:
        old_quantity = vq.quantity
        vq.quantity += quantity_delta
        _log_history(
            db,
            user_id,
            card.catalog_id,
            variant_type,
            "increased",
            source,
            old_quantity,
            vq.quantity,
        )
    else:
        db.add(
            models.CardVariantQuantity(
                card_id=card.id,
                variant_type=variant_type,
                quantity=quantity_delta,
            )
        )
        _log_history(
            db,
            user_id,
            card.catalog_id,
            variant_type,
            "added",
            source,
            None,
            quantity_delta,
        )


def _variant_types_for_add(
    db: Session, catalog_id: int, variant_type: str, all_variants: bool
) -> list[str]:
    if not all_variants:
        _check_variant_type(db, catalog_id, variant_type)
        return [variant_type]
    types = sorted(_valid_variant_types(db, catalog_id), key=variant_sort_key)
    if not types:
        raise HTTPException(
            status_code=400, detail="Catalog card has no known print variants"
        )
    return types


@router.post("", response_model=schemas.CardOut, status_code=201)
def add_card(
    payload: schemas.CardCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    catalog_card = db.get(models.CardCatalog, payload.catalog_id)
    if not catalog_card:
        raise HTTPException(status_code=404, detail="Catalog card not found")

    variant_types = _variant_types_for_add(
        db, payload.catalog_id, payload.variant_type, payload.all_variants
    )
    card = _get_or_create_card(db, current_user.id, payload.catalog_id)
    for vt in variant_types:
        _add_variant_quantity(
            db,
            card,
            current_user.id,
            vt,
            payload.quantity,
            "manual",
        )
    db.commit()
    db.refresh(card)
    return _to_card_out(db, card, current_user.language)


@router.post("/bulk", response_model=list[schemas.CardOut], status_code=201)
def bulk_add_cards(
    payload: schemas.CardBulkAddRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Add several catalog cards (each optionally a specific variant, or
    every variant the card has via `all_variants`) to the collection at once
    (e.g. from the Browse page's staging list). Unlike the single-card add,
    this validates every catalog_id/variant before writing anything, so an
    unknown card/variant never leaves a partial batch applied. A card/variant
    already owned has this batch's quantity added on top of what's already
    there, rather than erroring or overwriting.

    If deck_id is set, every queued card is also added to that deck (at the
    combined quantity being added to the collection across its variants) in
    the same transaction -- validated against the usual deck rules (60-card
    total, 4-copy max except Basic Energy, available >= requested) before
    anything is written, so a deck-limit violation rolls back the collection
    add too."""
    for item in payload.items:
        if not db.get(models.CardCatalog, item.catalog_id):
            raise HTTPException(status_code=404, detail="Catalog card not found")

    # Expand each item into (catalog_id, variant_type, quantity) entries,
    # merging duplicates (same catalog_id + variant_type queued more than
    # once) before writing anything.
    expanded: dict[tuple[int, str], int] = {}
    catalog_ids_in_order: list[int] = []
    for item in payload.items:
        variant_types = _variant_types_for_add(
            db, item.catalog_id, item.variant_type, item.all_variants
        )
        if item.catalog_id not in catalog_ids_in_order:
            catalog_ids_in_order.append(item.catalog_id)
        for vt in variant_types:
            key = (item.catalog_id, vt)
            expanded[key] = expanded.get(key, 0) + item.quantity

    deck = None
    if payload.deck_id is not None:
        deck = db.get(models.Deck, payload.deck_id)
        if not deck or deck.user_id != current_user.id:
            raise HTTPException(status_code=404, detail="Deck not found")
        if deck.deck_type == "phantom":
            raise HTTPException(
                status_code=400,
                detail='Phantom decks use "Paste a decklist" to add cards, not the '
                "Collection staging list",
            )

    cards_by_catalog_id: dict[int, models.Card] = {}
    for catalog_id in catalog_ids_in_order:
        cards_by_catalog_id[catalog_id] = _get_or_create_card(
            db, current_user.id, catalog_id
        )

    # Deck quantity per (catalog_id, variant_type) = this batch's queued
    # quantity for that exact variant -- a deck row now records which print
    # variant it holds, same as the collection side, so "add all variants"
    # queuing 2 standard + 2 reverse adds two separate deck_cards rows, not
    # one merged row of 4 -- see documentation/data-model.md's
    # "Variant-aware deck allocation".
    deck_add_quantity: dict[tuple[int, str], int] = {}
    for (catalog_id, vt), quantity in expanded.items():
        card = cards_by_catalog_id[catalog_id]
        _add_variant_quantity(db, card, current_user.id, vt, quantity, "manual")
        deck_add_quantity[(catalog_id, vt)] = quantity

    # Sessions here are autoflush=False -- the deck-availability check below
    # reads card.variant_quantities, which needs the rows just added above
    # actually visible first.
    db.flush()

    if deck is not None:
        deck_total = decks_router._deck_total(db, deck.id)
        # Running total per card across every variant this batch touches --
        # the 4-copy cap is a card-level rule, so 2 standard + 2 reverse of
        # the same card in one batch still has to be checked together.
        card_running_totals: dict[int, int] = {}
        resolved: list[tuple[models.DeckCard | None, models.Card, str, int]] = []
        for (catalog_id, vt), added_quantity in deck_add_quantity.items():
            card = cards_by_catalog_id[catalog_id]
            existing_deck_card = (
                db.query(models.DeckCard)
                .filter(
                    models.DeckCard.deck_id == deck.id,
                    models.DeckCard.card_id == card.id,
                    models.DeckCard.variant_type == vt,
                )
                .first()
            )
            existing_quantity = (
                existing_deck_card.quantity_in_deck if existing_deck_card else 0
            )
            new_quantity = existing_quantity + added_quantity

            card_running_totals.setdefault(
                card.id, decks_router._card_total_in_deck(db, deck.id, card.id)
            )
            card_new_total = card_running_totals[card.id] + added_quantity
            if (
                card_new_total > decks_router.MAX_COPIES_PER_CARD
                and not decks_router._is_basic_energy(card.catalog_card)
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f"Max {decks_router.MAX_COPIES_PER_CARD} copies of "
                    f'"{card.catalog_card.name}" per deck',
                )
            card_running_totals[card.id] = card_new_total

            variant_quantity = decks_router._variant_quantity(card, vt)
            allocated = decks_router._allocated_for(db, card.id, vt)
            available = variant_quantity - allocated + existing_quantity
            if added_quantity > available:
                raise HTTPException(
                    status_code=400,
                    detail=f'Only {available} copies of "{card.catalog_card.name}" ({vt}) available',
                )

            deck_total += added_quantity
            resolved.append((existing_deck_card, card, vt, new_quantity))

        if deck_total > decks_router.MAX_DECK_SIZE:
            raise HTTPException(
                status_code=400,
                detail=f"Deck cannot exceed {decks_router.MAX_DECK_SIZE} cards",
            )

        for existing_deck_card, card, vt, new_quantity in resolved:
            if existing_deck_card:
                decks_router._log_deck_history(
                    db,
                    deck.id,
                    "card_quantity_changed",
                    detail=card.catalog_card.name,
                    old_value=str(existing_deck_card.quantity_in_deck),
                    new_value=str(new_quantity),
                    variant_type=vt,
                )
                existing_deck_card.quantity_in_deck = new_quantity
            else:
                db.add(
                    models.DeckCard(
                        deck_id=deck.id,
                        card_id=card.id,
                        variant_type=vt,
                        quantity_in_deck=new_quantity,
                    )
                )
                decks_router._log_deck_history(
                    db,
                    deck.id,
                    "card_added",
                    detail=card.catalog_card.name,
                    new_value=str(new_quantity),
                    variant_type=vt,
                )
        decks_router._recompute_has_wdc_cards(db, deck.id)

    db.commit()
    result_cards = list(cards_by_catalog_id.values())
    for card in result_cards:
        db.refresh(card)
    return _to_cards_out(db, result_cards, current_user.language)


@router.get("/export", response_model=schemas.CollectionExport)
def export_collection(
    response: Response,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    response.headers["Content-Disposition"] = "attachment; filename=collection.json"
    cards = (
        db.query(models.Card)
        .join(models.CardCatalog)
        .options(
            joinedload(models.Card.catalog_card),
            joinedload(models.Card.variant_quantities),
        )
        .filter(models.Card.user_id == current_user.id)
        .all()
    )
    return schemas.CollectionExport(
        cards=[
            schemas.CollectionExportItem(
                name=c.catalog_card.name,
                set_name=c.catalog_card.set_name,
                set_code=c.catalog_card.set_code,
                card_number=c.catalog_card.card_number,
                image_path=c.catalog_card.image_path,
                variants=[
                    schemas.CardVariantOut.model_validate(vq)
                    for vq in c.variant_quantities
                ],
            )
            for c in cards
        ]
    )


@router.post("/import", response_model=schemas.CollectionImportResult)
def import_collection(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Import a collection export. All-or-nothing, like deck import-all: every
    entry is validated (image_path present, each variant's quantity >= 1 and
    variant_type matches a card_catalog_variants row, and the whole entry
    matches a catalog card) before anything is written; if any entry fails,
    the whole import is rejected and nothing changes. Each variant's quantity
    **replaces** (not adds to) any existing owned amount for that specific
    variant -- a variant present in the card's current collection but absent
    from the imported entry's `variants` is left untouched, not zeroed out."""
    if not file.filename or not file.filename.endswith(".json"):
        logger.warning(
            "Collection import: rejected filename=%r (not .json)", file.filename
        )
        raise HTTPException(status_code=400, detail="Expected a .json file")

    try:
        data = json.load(file.file)
    except json.JSONDecodeError as exc:
        logger.warning(
            "Collection import: rejected invalid JSON in %r (%s)", file.filename, exc
        )
        raise HTTPException(status_code=400, detail="Invalid JSON file")

    items = data.get("cards")
    if not isinstance(items, list) or not items:
        logger.warning(
            "Collection import: rejected %r, no 'cards' list (got %s)",
            file.filename,
            type(items).__name__,
        )
        raise HTTPException(status_code=400, detail="Export file has no cards")

    resolved: list[tuple[models.CardCatalog, list[tuple[str, int]]]] = []
    for item in items:
        image_path = item.get("image_path")
        raw_variants = item.get("variants")
        if not image_path or not isinstance(raw_variants, list) or not raw_variants:
            logger.warning("Collection import: rejected malformed item %r", item)
            raise HTTPException(
                status_code=400, detail=f"Invalid card entry {item!r} in import file"
            )

        catalog_card = (
            db.query(models.CardCatalog)
            .filter(models.CardCatalog.image_path == image_path)
            .first()
        )
        if not catalog_card:
            logger.warning(
                "Collection import: rejected, no catalog card for image_path=%s",
                image_path,
            )
            raise HTTPException(
                status_code=400,
                detail=f'Unknown card "{item.get("name", image_path)}" not in catalog',
            )

        valid_types = _valid_variant_types(db, catalog_card.id)
        entry_variants: list[tuple[str, int]] = []
        for v in raw_variants:
            vt = v.get("variant_type")
            quantity = v.get("quantity")
            if vt not in valid_types or not isinstance(quantity, int) or quantity < 1:
                logger.warning(
                    "Collection import: rejected malformed variant %r in item %r",
                    v,
                    item,
                )
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid variant entry {v!r} for "
                    f'"{item.get("name", image_path)}" in import file',
                )
            entry_variants.append((vt, quantity))

        resolved.append((catalog_card, entry_variants))

    imported = 0
    imported_quantity = 0
    for catalog_card, entry_variants in resolved:
        card = _get_or_create_card(db, current_user.id, catalog_card.id)
        for vt, quantity in entry_variants:
            vq = (
                db.query(models.CardVariantQuantity)
                .filter(
                    models.CardVariantQuantity.card_id == card.id,
                    models.CardVariantQuantity.variant_type == vt,
                )
                .first()
            )
            if vq:
                old_quantity = vq.quantity
                vq.quantity = quantity
                if quantity != old_quantity:
                    action = "increased" if quantity > old_quantity else "decreased"
                    _log_history(
                        db,
                        current_user.id,
                        catalog_card.id,
                        vt,
                        action,
                        "import",
                        old_quantity,
                        quantity,
                    )
            else:
                db.add(
                    models.CardVariantQuantity(
                        card_id=card.id,
                        variant_type=vt,
                        quantity=quantity,
                    )
                )
                _log_history(
                    db,
                    current_user.id,
                    catalog_card.id,
                    vt,
                    "added",
                    "import",
                    None,
                    quantity,
                )
            imported_quantity += quantity
        imported += 1

    db.commit()
    logger.info(
        "Collection import: imported %d card(s) from %r", imported, file.filename
    )
    return schemas.CollectionImportResult(
        imported=imported, imported_quantity=imported_quantity
    )


@router.get("/history", response_model=schemas.CollectionHistoryPage)
def get_history(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    search: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    query = (
        db.query(models.CollectionHistory)
        .join(models.CardCatalog)
        .filter(models.CollectionHistory.user_id == current_user.id)
        .order_by(
            models.CollectionHistory.created_at.desc(),
            models.CollectionHistory.id.desc(),
        )
    )
    if search:
        query = query.filter(models.CardCatalog.name.ilike(f"%{search}%"))
    total = query.count()
    entries = query.offset((page - 1) * page_size).limit(page_size).all()
    items = [
        schemas.CollectionHistoryOut(
            id=h.id,
            catalog_id=h.catalog_id,
            variant_type=h.variant_type,
            action=h.action,
            source=h.source,
            old_quantity=h.old_quantity,
            new_quantity=h.new_quantity,
            created_at=h.created_at,
            name=resolve_display_name(h.catalog_card, current_user.language),
            set_name=resolve_set_name(h.catalog_card, current_user.language),
            image_path=resolve_image_path(h.catalog_card, current_user.language),
        )
        for h in entries
    ]
    return schemas.CollectionHistoryPage(
        total=total, page=page, page_size=page_size, items=items
    )


@router.get("/{card_id}", response_model=schemas.CardOut)
def get_card(
    card_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    card = _get_owned_card_or_404(db, card_id, current_user.id)
    return _to_card_out(db, card, current_user.language)


@router.put("/{card_id}", response_model=schemas.CardOut | None)
def update_card(
    card_id: int,
    payload: schemas.CardUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Sets one variant's quantity to an absolute value -- each
    variant is edited independently (see documentation/data-model.md's
    `card_variant_quantities`), not as a split of one combined total.
    quantity=0 deletes that variant's row; if it was the last one, the whole
    card row is deleted too and this returns `null` (same as DELETE
    /api/cards/{id}, just via PUT so a single "set this variant's quantity"
    call from a stepper doesn't need special-casing 0 on the client)."""
    card = _get_owned_card_or_404(db, card_id, current_user.id)
    if payload.quantity > 0:
        _check_variant_type(db, card.catalog_id, payload.variant_type)

    vq = (
        db.query(models.CardVariantQuantity)
        .filter(
            models.CardVariantQuantity.card_id == card.id,
            models.CardVariantQuantity.variant_type == payload.variant_type,
        )
        .first()
    )
    existing_quantity = vq.quantity if vq else 0

    # Variant-scoped: a deck now records which specific variant's copies it
    # holds (see documentation/data-model.md's "Variant-aware deck
    # allocation"), so reducing *this* variant's quantity must respect only
    # what's allocated from this variant, not the card's other variants.
    allocated = decks_router._allocated_for(db, card_id, payload.variant_type)
    if payload.quantity < allocated:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot reduce quantity below {allocated} copies already allocated to decks",
        )

    if payload.quantity == 0:
        if vq:
            _log_history(
                db,
                current_user.id,
                card.catalog_id,
                payload.variant_type,
                "removed",
                "manual",
                existing_quantity,
                None,
            )
            db.delete(vq)
        remaining_total = card_variants.total_quantity(card) - existing_quantity
        if remaining_total == 0:
            db.delete(card)
            db.commit()
            return None
        db.commit()
        db.refresh(card)
        return _to_card_out(db, card, current_user.language)

    if vq:
        old_quantity = vq.quantity
        vq.quantity = payload.quantity
    else:
        old_quantity = None
        db.add(
            models.CardVariantQuantity(
                card_id=card.id,
                variant_type=payload.variant_type,
                quantity=payload.quantity,
            )
        )

    if old_quantity != payload.quantity:
        action = (
            "added"
            if old_quantity is None
            else ("increased" if payload.quantity > old_quantity else "decreased")
        )
        _log_history(
            db,
            current_user.id,
            card.catalog_id,
            payload.variant_type,
            action,
            "manual",
            old_quantity,
            payload.quantity,
        )
    db.commit()
    db.refresh(card)
    return _to_card_out(db, card, current_user.language)


@router.delete("", response_model=schemas.CollectionWipeResult)
def delete_all_cards(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Wipe the current user's own collection: every one of their cards, every
    one of their decks (and its deck history), every deck-card link, and every
    combat record referencing one of their decks (combats reference decks, so
    they can't be left dangling once a deck is gone -- this can delete a combat
    even if the *other* side's deck belongs to a different user). Other users'
    data is untouched. Intended as a full reset, e.g. for testing."""
    cards = (
        db.query(models.Card)
        .options(joinedload(models.Card.variant_quantities))
        .filter(models.Card.user_id == current_user.id)
        .all()
    )
    card_count = len(cards)
    own_deck_ids = [
        d.id
        for d in db.query(models.Deck.id).filter(models.Deck.user_id == current_user.id)
    ]
    deck_count = len(own_deck_ids)

    for card in cards:
        for vq in card.variant_quantities:
            _log_history(
                db,
                current_user.id,
                card.catalog_id,
                vq.variant_type,
                "removed",
                "manual",
                vq.quantity,
                None,
            )

    if own_deck_ids:
        db.query(models.Combat).filter(
            models.Combat.deck_a_id.in_(own_deck_ids)
            | models.Combat.deck_b_id.in_(own_deck_ids)
        ).delete(synchronize_session=False)
        db.query(models.DeckCard).filter(
            models.DeckCard.deck_id.in_(own_deck_ids)
        ).delete(synchronize_session=False)
        db.query(models.Deck).filter(models.Deck.id.in_(own_deck_ids)).delete(
            synchronize_session=False
        )
    db.query(models.Card).filter(models.Card.user_id == current_user.id).delete(
        synchronize_session=False
    )
    db.commit()

    logger.warning(
        "delete-all-cards: user_id=%s wiped %d card(s) and %d deck(s)",
        current_user.id,
        card_count,
        deck_count,
    )
    return schemas.CollectionWipeResult(
        deleted_cards=card_count, deleted_decks=deck_count
    )


@router.delete("/{card_id}", status_code=204)
def delete_card(
    card_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    card = _get_owned_card_or_404(db, card_id, current_user.id)

    in_deck = (
        db.query(models.DeckCard).filter(models.DeckCard.card_id == card_id).first()
    )
    if in_deck:
        raise HTTPException(
            status_code=400,
            detail="Card is in a deck; remove it from all decks before deleting",
        )

    for vq in card.variant_quantities:
        _log_history(
            db,
            current_user.id,
            card.catalog_id,
            vq.variant_type,
            "removed",
            "manual",
            vq.quantity,
            None,
        )
    db.delete(card)
    db.commit()
