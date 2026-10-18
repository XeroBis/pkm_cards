import io
import logging
import queue
import shutil
import tempfile
import threading
import zipfile
from collections.abc import Callable
from pathlib import Path

import numpy as np
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy import Integer, and_, case, cast, desc, distinct, func, or_, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from starlette.background import BackgroundTask

from core.auth import get_current_user, require_admin, require_auth
from core.database import SessionLocal, get_db
from domains.catalog import search as catalog_search
from domains.catalog.refresh import card_details, clip_embed, html_import, step_progress
from domains.catalog.refresh.image_scraper import (
    image_path_for,
    scrape_images,
    use_energies_french_fallback,
)
from domains.catalog.refresh.name_normalize import to_catalog_style
from domains.catalog.refresh.set_logos import scrape_logos_symbols
from domains.catalog.refresh.thumbnails import (
    backfill_catalog_thumbnails,
    generate_thumbnail_if_missing,
)
from domains.catalog.refresh.variant_icons import (
    download_variant_icons,
    variant_icon_fallback,
    variant_icon_sources,
)
from domains.decks import conversion as decklist_convert
from domains.shared import models, schemas
from domains.shared.image_lang import (
    resolve_display_name,
    resolve_image_path,
    resolve_series_name,
    resolve_set_name,
)
from domains.shared.variant_order import (
    ALL_VARIANT_TYPES,
    variant_order_expr,
    variant_sort_key,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/catalog", tags=["catalog"], dependencies=[Depends(require_auth)]
)

DATA_DIR = Path("data")

public_router = APIRouter(prefix="/api/public/variant-icons", tags=["catalog"])


@public_router.get("/{filename}")
def get_variant_icon(filename: str):
    # Only the known badge files are public; no arbitrary data-tree access.
    if filename not in variant_icon_sources():
        raise HTTPException(404, "Unknown variant symbol")
    path = DATA_DIR / "variant-icons" / filename
    if not path.is_file():
        return Response(
            variant_icon_fallback(filename),
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-store"},
        )
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


SORT_OPTIONS = catalog_search.SORT_OPTIONS


def _catalog_out(
    row: models.CardCatalog, language: str | None
) -> schemas.CardCatalogOut:
    """CardCatalogOut with display fields resolved to the viewer's language --
    see image_lang.py. Only for display responses (Browse, Set detail, the
    card detail modal), never for /export (CardCatalogExport stays the raw
    canonical row -- see its own docstring)."""
    out = schemas.CardCatalogOut.model_validate(row)
    out.name = resolve_display_name(row, language)
    out.set_name = resolve_set_name(row, language)
    out.image_path = resolve_image_path(row, language)
    return out


@router.get("", response_model=schemas.CardCatalogPage)
def browse_catalog(
    search: str | None = Query(
        default=None,
        description="Partial, case-insensitive name match against either "
        "the English or French name. A leading `^` anchors to the start of "
        "the name and a trailing `$` anchors to the end (e.g. `^Pika` "
        "matches names starting with Pika, `chu$` matches names ending "
        "with chu, `^Pikachu$` requires an exact match).",
    ),
    set_code: str | None = Query(default=None),
    set_name: str | None = Query(
        default=None, description="Partial, case-insensitive set name match"
    ),
    supertype: list[str] | None = Query(
        default=None,
        description="Repeated for multi-select: Pokémon, Trainer, Energy",
    ),
    rarity: list[str] | None = Query(
        default=None,
        description="Repeated for multi-select, exact match on rarity, e.g. Rare, Common. "
        "The frontend expands a selected rarity *category* (see "
        "rarity-category.util.ts) into its raw card_catalog.rarity members "
        "before sending this -- the backend only ever sees/matches raw values.",
    ),
    card_number: str | None = Query(
        default=None,
        description="Partial match on the card's number within its set "
        "(card_catalog.card_number, e.g. '25' matches '025').",
    ),
    variant_type: list[str] | None = Query(
        default=None,
        description="Repeated for multi-select: only cards that have a "
        "card_catalog_variants row of this type (e.g. 'reverse_pokeball') "
        "-- print-variant *existence*, not ownership.",
    ),
    sort: str = Query(
        default="name_asc", description=f"One of: {', '.join(SORT_OPTIONS)}"
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    query = db.query(models.CardCatalog)
    if search:
        # card_catalog.name/display_name keep their real punctuation
        # (e.g. "Lillie's Determination", "Mr. Mime", "Type: Null"), but a
        # plain-typed search term doesn't -- strip the same punctuation from
        # both DB columns and the search term before comparing.
        # `^`/`$` mimic regex anchors: a leading `^` requires the name to
        # start with the rest of the term, a trailing `$` requires it to end
        # with it, and both together require an exact match. They're stripped
        # off before normalizing/matching and only control how the ILIKE
        # pattern's `%` wildcards are placed below.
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
    if set_name:
        query = query.filter(models.CardCatalog.set_name.ilike(f"%{set_name}%"))
    if supertype:
        query = query.filter(models.CardCatalog.supertype.in_(supertype))
    if rarity:
        query = query.filter(models.CardCatalog.rarity.in_(rarity))
    if card_number:
        query = query.filter(models.CardCatalog.card_number.ilike(f"%{card_number}%"))
    if variant_type:
        query = query.filter(
            models.CardCatalog.id.in_(
                db.query(models.CardCatalogVariant.card_catalog_id).filter(
                    models.CardCatalogVariant.variant_type.in_(variant_type)
                )
            )
        )

    # card_catalog.display_name is the card's own French name (see
    # catalog_refresh/html_import.py), so this can order/paginate in SQL for
    # both languages instead of pulling every matching row into Python.
    name_column = (
        models.CardCatalog.display_name
        if current_user.language == "fr"
        else models.CardCatalog.name
    )
    order_by = catalog_search.order_by(sort, name_column=name_column)
    # A window-function COUNT(*) OVER() rides along with the page query
    # itself, in place of a second COUNT(*) query re-scanning the same
    # filtered rows -- but it only appears on rows the LIMIT/OFFSET actually
    # returns, so a page past the end of the result set (empty `rows`) falls
    # back to a real count() rather than reporting a bogus 0 total.
    rows = (
        query.add_columns(func.count().over().label("total"))
        .order_by(*order_by)
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    items = [_catalog_out(row[0], current_user.language) for row in rows]
    total = rows[0].total if rows else query.count()
    return schemas.CardCatalogPage(
        total=total, page=page, page_size=page_size, items=items
    )


@router.get("/sets")
def list_sets(
    rarity: list[str] | None = Query(
        None,
        description="Repeated for multi-select, exact match on rarity, same "
        "raw-value contract as GET /api/catalog's rarity param -- narrows "
        "completion_percent's owned/total ratio to only cards with one of "
        "these rarities, including all numbering. "
        "Omitted/empty means every rarity, matching the endpoint's original "
        "behavior.",
    ),
    reverse: bool = Query(
        False,
        description="When true, switches completion_percent from counting "
        "cards to counting print-variant tiles -- one unit per "
        "card_catalog_variants row (standard included) among matching "
        "cards, owned per unit iff a card_variant_quantities row exists for "
        "that exact (card, variant_type) with quantity > 0.",
    ),
    variant_type: list[str] | None = Query(
        None,
        description="Repeated print types; completion counts each selected print independently.",
    ),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """One row per set, aggregating the set-level facts denormalized onto
    every card_catalog row -- used by the Browse filter dropdown and the
    Sets page (see features.md's "Sets"). `series` is literally the DATA/
    top-level folder this set was imported from (e.g. "Mega Evolution",
    "Scarlet & Violet", "World Championships") -- there's no separate
    derived "category" grouping any more, sets are already grouped exactly
    the way they sit in DATA/.

    Selected variants count each existing print independently across all
    numbering, with exact positive print ownership. No matches returns null.
    Legacy reverse counts every print tile when no variants are supplied.

    logo_path/logo_path_fr/symbol_path are relative to /card-images/ (see
    main.py), pointing at the files catalog_refresh/set_logos.py downloads
    -- not guaranteed to exist on disk (a set whose logo never resolved),
    the frontend falls back to no image on a 404 the same way it always
    has."""
    if variant_type and any(value not in ALL_VARIANT_TYPES for value in variant_type):
        raise HTTPException(422, "Unknown variant type")
    release_date_min = func.min(models.CardCatalog.release_date)
    card_count_max = func.max(models.CardCatalog.card_count)
    series_pick = func.max(models.CardCatalog.series)
    set_name_fr_pick = func.max(models.CardCatalog.set_name_fr)
    numeric_card_number = case(
        (
            models.CardCatalog.card_number.op("~")(r"^\d+$"),
            cast(models.CardCatalog.card_number, Integer),
        ),
        else_=None,
    )
    is_normal_numbering_base = and_(
        numeric_card_number.isnot(None),
        numeric_card_number <= models.CardCatalog.card_count,
    )
    is_included = is_normal_numbering_base
    if variant_type or reverse:
        is_included = models.CardCatalog.rarity.in_(rarity) if rarity else true()
    elif rarity:
        is_included = models.CardCatalog.rarity.in_(rarity)

    query = db.query(
        models.CardCatalog.set_code,
        models.CardCatalog.set_name,
        set_name_fr_pick.label("set_name_fr"),
        series_pick.label("series"),
        card_count_max.label("card_count"),
        release_date_min.label("release_date"),
    ).outerjoin(
        models.Card,
        and_(
            models.Card.catalog_id == models.CardCatalog.id,
            models.Card.user_id == current_user.id,
        ),
    )
    if reverse or variant_type:
        query = query.outerjoin(
            models.CardCatalogVariant,
            models.CardCatalogVariant.card_catalog_id == models.CardCatalog.id,
        ).outerjoin(
            models.CardVariantQuantity,
            and_(
                models.CardVariantQuantity.card_id == models.Card.id,
                models.CardVariantQuantity.variant_type
                == models.CardCatalogVariant.variant_type,
            ),
        )
        if variant_type:
            is_included = and_(
                is_included,
                models.CardCatalogVariant.variant_type.in_(variant_type),
            )
        total_normal = func.count(case((is_included, models.CardCatalogVariant.id)))
        is_owned_tile = and_(
            is_included,
            models.CardVariantQuantity.id.isnot(None),
            models.CardVariantQuantity.quantity > 0,
        )
        owned_normal = func.count(case((is_owned_tile, models.CardCatalogVariant.id)))
    else:
        total_normal = func.count(case((is_included, models.CardCatalog.id)))
        is_owned = and_(
            is_included,
            models.Card.variant_quantities.any(models.CardVariantQuantity.quantity > 0),
        )
        owned_normal = func.count(case((is_owned, models.CardCatalog.id)))
    query = query.add_columns(
        total_normal.label("total_normal"), owned_normal.label("owned_normal")
    )
    rows = (
        query.group_by(models.CardCatalog.set_code, models.CardCatalog.set_name)
        # Keep World Championship Deck printings together after the Scarlet
        # & Violet era rather than interleaving them by release date.
        .order_by(
            case((series_pick == "World Championships", 1), else_=0),
            desc(release_date_min).nulls_last(),
            models.CardCatalog.set_name,
        ).all()
    )
    sets = [
        {
            "set_code": code,
            "set_name": (
                set_name_fr if current_user.language == "fr" and set_name_fr else name
            ),
            "set_name_fr": set_name_fr,
            "series": series,
            "series_display_name": resolve_series_name(series, current_user.language),
            "card_count": card_count,
            "release_date": release_date,
            "logo_path": f"{series}/{code}/{code}_logo_EN.png" if series else None,
            "logo_path_fr": f"{series}/{code}/{code}_logo_FR.png" if series else None,
            "symbol_path": f"{series}/{code}/{code}_symbol.png" if series else None,
            "completion_percent": (
                round(owned_normal / total_normal * 100) if total_normal else None
            ),
        }
        for code, name, set_name_fr, series, card_count, release_date, total_normal, owned_normal in rows
    ]
    return sets


@router.get("/missing-intervals", response_model=list[schemas.MissingSetIntervalsOut])
def list_missing_intervals(
    rarity: list[str] | None = Query(
        None,
        description="Repeated raw card_catalog.rarity values to include. Omitted means every rarity.",
    ),
    reverse: bool = Query(
        False,
        description="When true, a number stays missing until its plain reverse print is owned.",
    ),
    variant_type: str | None = Query(
        None, description="One specific catalog-supported print type."
    ),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Missing numeric card IDs, collapsed into inclusive intervals per set.

    This is intentionally a compact shopping view rather than a card list:
    only numeric IDs can form intervals, and a repeated ID is removed only
    once every eligible catalog row with that ID is owned.
    """
    requested_variant = variant_type or ("reverse" if reverse else None)
    if requested_variant is not None and requested_variant not in ALL_VARIANT_TYPES:
        raise HTTPException(422, "Unknown print variant type")
    numeric_card_number = case(
        (
            models.CardCatalog.card_number.op("~")(r"^\d+$"),
            cast(models.CardCatalog.card_number, Integer),
        ),
        else_=None,
    )
    query = (
        db.query(
            models.CardCatalog.id.label("catalog_id"),
            models.CardCatalog.set_code,
            models.CardCatalog.set_name,
            models.CardCatalog.set_name_fr,
            models.CardCatalog.series,
            numeric_card_number.label("card_number"),
            models.CardCatalog.rarity,
            models.Card.id.label("owned_card_id"),
        )
        .outerjoin(
            models.Card,
            and_(
                models.Card.catalog_id == models.CardCatalog.id,
                models.Card.user_id == current_user.id,
            ),
        )
        .filter(numeric_card_number.isnot(None))
    )
    # The selected rarities are the missing-ID anchors. Other rarities are
    # only allowed to bridge two anchors, never to create an interval alone.
    if requested_variant:
        query = query.outerjoin(
            models.CardVariantQuantity,
            and_(
                models.CardVariantQuantity.card_id == models.Card.id,
                models.CardVariantQuantity.variant_type == requested_variant,
            ),
        )
        query = query.add_columns(
            models.CardVariantQuantity.quantity.label("variant_quantity"),
        )

    if requested_variant:
        query = query.filter(
            db.query(models.CardCatalogVariant.id)
            .filter(
                models.CardCatalogVariant.card_catalog_id == models.CardCatalog.id,
                models.CardCatalogVariant.variant_type == requested_variant,
            )
            .exists()
        )

    # catalog_id -> metadata, selected by rarity, owned in the requested
    # print mode. Variant mode checks only the requested existing print.
    card_statuses: dict[int, dict[str, object]] = {}
    for row in query.all():
        catalog_id, code, name, name_fr, series, number, card_rarity, owned_card_id = (
            row[:8]
        )
        status = card_statuses.setdefault(
            catalog_id,
            {
                "code": code,
                "name": name_fr if current_user.language == "fr" and name_fr else name,
                "series": series,
                "number": number,
                "selected": not rarity or card_rarity in rarity,
                "owned": owned_card_id is not None,
            },
        )
        if requested_variant:
            (variant_quantity,) = row[8:]
            status["owned"] = bool(status["owned"]) and (variant_quantity or 0) > 0

    # Per printed number: a missing selected card is an anchor, an owned
    # selected card is a stop, and an unselected-only number is a bridge.
    grouped: dict[tuple[str, str, str | None], dict[int, str]] = {}
    for status in card_statuses.values():
        key = (status["code"], status["name"], status["series"])
        number = status["number"]
        previous = grouped.setdefault(key, {}).get(number)
        if status["selected"] and not status["owned"]:
            grouped[key][number] = "anchor"
        elif status["selected"] and previous != "anchor":
            grouped[key][number] = "stop"
        elif previous is None:
            grouped[key][number] = "bridge"

    def intervals(states: dict[int, str]) -> list[dict[str, int]]:
        result: list[dict[str, int]] = []
        run: list[tuple[int, str]] = []

        def flush_run() -> None:
            start: int | None = None
            last_anchor: int | None = None
            for number, state in run:
                if state == "stop":
                    if start is not None and last_anchor is not None:
                        result.append(
                            {"start_number": start, "end_number": last_anchor}
                        )
                    start = None
                    last_anchor = None
                elif state == "anchor":
                    start = number if start is None else start
                    last_anchor = number
            if start is not None and last_anchor is not None:
                result.append({"start_number": start, "end_number": last_anchor})

        previous: int | None = None
        for number, state in sorted(states.items()):
            if previous is not None and number != previous + 1:
                flush_run()
                run = []
            run.append((number, state))
            previous = number
        flush_run()
        return result

    rows = [
        {
            "set_code": code,
            "set_name": name,
            "series": series,
            "symbol_path": f"{series}/{code}/{code}_symbol.png" if series else None,
            "missing_count": sum(state == "anchor" for state in states.values()),
            "intervals": intervals(states),
            "missing_numbers": sorted(
                n for n, state in states.items() if state == "anchor"
            ),
            "owned_numbers": sorted(
                n for n, state in states.items() if state == "stop"
            ),
            "excluded_numbers": sorted(
                n for n, state in states.items() if state == "bridge"
            ),
        }
        for (code, name, series), states in grouped.items()
        if any(state == "anchor" for state in states.values())
    ]
    return sorted(rows, key=lambda row: (row["set_name"].lower(), row["set_code"]))


@router.get("/sets/{set_code}/cards", response_model=list[schemas.CardCatalogOut])
def list_set_cards(
    set_code: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Every card in one set, for the Set detail page.

    card_number is stored as text, so plain sorting would put "10" before
    "2" -- numeric card numbers are cast to int and sorted as numbers, with
    non-numeric ones (secret rares like "TG01", promos) sorted after."""
    numeric_card_number = case(
        (
            models.CardCatalog.card_number.op("~")(r"^\d+$"),
            cast(models.CardCatalog.card_number, Integer),
        ),
        else_=None,
    )
    cards = (
        db.query(models.CardCatalog)
        .options(selectinload(models.CardCatalog.variants))
        .filter(models.CardCatalog.set_code == set_code)
        .order_by(numeric_card_number.nulls_last(), models.CardCatalog.card_number)
        .all()
    )
    if not cards:
        raise HTTPException(status_code=404, detail="Set not found")
    return [_catalog_out(card, current_user.language) for card in cards]


def _missing_cards_for_sets(
    db: Session,
    user_id: int,
    set_codes: list[str],
    rarity: list[str] | None,
    exclude_deck_allocated: bool,
    variant_type: str | None = None,
) -> list[models.CardCatalog]:
    """Every card across `set_codes` the user doesn't own at all (owned
    quantity == 0), optionally narrowed to `rarity`, ordered by set then
    card number -- shared by the single-set and combined multi-set "export
    missing cards" endpoints below."""
    numeric_card_number = case(
        (
            models.CardCatalog.card_number.op("~")(r"^\d+$"),
            cast(models.CardCatalog.card_number, Integer),
        ),
        else_=None,
    )
    allocated_subquery = (
        db.query(
            models.DeckCard.card_id.label("card_id"),
            func.sum(models.DeckCard.quantity_in_deck).label("allocated"),
        )
        .filter(
            true()
            if variant_type is None
            else models.DeckCard.variant_type == variant_type
        )
        .group_by(models.DeckCard.card_id)
        .subquery()
    )
    variant_totals_subquery = (
        db.query(
            models.CardVariantQuantity.card_id.label("card_id"),
            func.sum(models.CardVariantQuantity.quantity).label("total_quantity"),
        )
        .filter(
            true()
            if variant_type is None
            else models.CardVariantQuantity.variant_type == variant_type
        )
        .group_by(models.CardVariantQuantity.card_id)
        .subquery()
    )
    owned_qty = func.coalesce(variant_totals_subquery.c.total_quantity, 0)
    if exclude_deck_allocated:
        owned_qty = owned_qty - func.coalesce(allocated_subquery.c.allocated, 0)
    query = (
        db.query(models.CardCatalog)
        .outerjoin(
            models.Card,
            and_(
                models.Card.catalog_id == models.CardCatalog.id,
                models.Card.user_id == user_id,
            ),
        )
        .outerjoin(
            variant_totals_subquery,
            variant_totals_subquery.c.card_id == models.Card.id,
        )
    )
    if exclude_deck_allocated:
        query = query.outerjoin(
            allocated_subquery, allocated_subquery.c.card_id == models.Card.id
        )
    query = query.filter(models.CardCatalog.set_code.in_(set_codes)).filter(
        owned_qty <= 0
    )
    if rarity:
        query = query.filter(models.CardCatalog.rarity.in_(rarity))
    if variant_type is not None:
        query = query.filter(
            models.CardCatalog.variants.any(
                models.CardCatalogVariant.variant_type == variant_type
            )
        )
    return query.order_by(
        models.CardCatalog.set_code,
        numeric_card_number.nulls_last(),
        models.CardCatalog.card_number,
    ).all()


def _render_missing_cards_text(
    cards: list[models.CardCatalog], format: str, language: str
) -> str:
    entries = [
        decklist_convert.ConvertedEntry(
            quantity=1,
            raw_line="",
            matched=True,
            name=card.display_name if language == "fr" else card.name,
            **decklist_convert.cardmarket_move_names(card, language),
            set_name=decklist_convert.clean_set_name(card.set_name),
            set_code=card.set_code,
            card_number=card.card_number,
            image_path=card.image_path,
            catalog_id=card.id,
            supertype=card.supertype,
        )
        for card in cards
    ]
    return (
        decklist_convert.render_tcgplayer(entries)
        if format == "tcgplayer"
        else decklist_convert.render_cardmarket(entries)
    )


_MISSING_RARITY_QUERY = Query(
    default=None,
    description="Repeated for multi-select, exact match on rarity, same "
    "raw-value contract as GET /api/catalog's rarity param.",
)
_MISSING_EXCLUDE_DECK_QUERY = Query(
    False,
    description="When true, also subtracts copies currently allocated "
    "to any deck from owned quantity before deciding what's missing.",
)


@router.get("/sets/{set_code}/missing/text", response_class=Response)
def export_set_missing_text(
    set_code: str,
    rarity: list[str] | None = _MISSING_RARITY_QUERY,
    format: str = Query("cardmarket", pattern="^(tcgplayer|cardmarket)$"),
    language: str = Query("en", pattern="^(en|fr)$"),
    exclude_deck_allocated: bool = _MISSING_EXCLUDE_DECK_QUERY,
    variant_type: str | None = Query(
        None, description="Only missing copies of this exact catalog print variant."
    ),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """TCGplayer/PTCGL- or Cardmarket-format list of every card in this set
    the current user doesn't own at all (owned quantity == 0)."""
    set_exists = (
        db.query(models.CardCatalog.id)
        .filter(models.CardCatalog.set_code == set_code)
        .first()
        is not None
    )
    if not set_exists:
        raise HTTPException(status_code=404, detail="Set not found")

    if variant_type is not None and variant_type not in ALL_VARIANT_TYPES:
        raise HTTPException(status_code=422, detail="Unknown variant type")
    cards = _missing_cards_for_sets(
        db, current_user.id, [set_code], rarity, exclude_deck_allocated, variant_type
    )
    text = _render_missing_cards_text(cards, format, language)
    return Response(content=text, media_type="text/plain")


@router.post("/sets/missing/text", response_class=Response)
def export_multi_set_missing_text(
    payload: schemas.MultiSetExportRequest,
    rarity: list[str] | None = _MISSING_RARITY_QUERY,
    format: str = Query("cardmarket", pattern="^(tcgplayer|cardmarket)$"),
    language: str = Query("en", pattern="^(en|fr)$"),
    exclude_deck_allocated: bool = _MISSING_EXCLUDE_DECK_QUERY,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Combined "export missing cards" across several sets at once."""
    unknown = set(payload.set_codes) - {
        row[0]
        for row in db.query(distinct(models.CardCatalog.set_code))
        .filter(models.CardCatalog.set_code.in_(payload.set_codes))
        .all()
    }
    if unknown:
        raise HTTPException(
            status_code=404, detail=f"Set(s) not found: {', '.join(sorted(unknown))}"
        )

    cards = _missing_cards_for_sets(
        db, current_user.id, payload.set_codes, rarity, exclude_deck_allocated
    )
    text = _render_missing_cards_text(cards, format, language)
    return Response(content=text, media_type="text/plain")


@router.get("/supertypes")
def list_supertypes(db: Session = Depends(get_db)):
    rows = (
        db.query(distinct(models.CardCatalog.supertype))
        .filter(models.CardCatalog.supertype.isnot(None))
        .order_by(models.CardCatalog.supertype)
        .all()
    )
    return [r[0] for r in rows]


@router.get("/rarities")
def list_rarities(db: Session = Depends(get_db)):
    rows = (
        db.query(distinct(models.CardCatalog.rarity))
        .filter(models.CardCatalog.rarity.isnot(None))
        .order_by(models.CardCatalog.rarity)
        .all()
    )
    return [r[0] for r in rows]


@router.get("/variant-types")
def list_variant_types(db: Session = Depends(get_db)):
    """Which non-`standard` print variant types actually exist anywhere in
    the catalog right now -- drives Browse's "Filter by print variant"."""
    rows = (
        db.query(distinct(models.CardCatalogVariant.variant_type))
        .filter(models.CardCatalogVariant.variant_type != "standard")
        .all()
    )
    return sorted((r[0] for r in rows), key=variant_sort_key)


@router.patch("/{catalog_id}", response_model=schemas.CardCatalogOut)
def update_catalog_card_name(
    catalog_id: int,
    payload: schemas.CardCatalogNameUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Correct a card_catalog row's English name (e.g. a source typo).
    Doesn't touch display_name -- the French name comes independently from
    the DATA/ French grid HTML, fix that at the source instead."""
    row = db.get(models.CardCatalog, catalog_id)
    if not row:
        raise HTTPException(status_code=404, detail="Card not found")
    row.name = payload.name.strip()
    db.commit()
    db.refresh(row)
    return _catalog_out(row, current_user.language)


@router.get(
    "/export",
    response_model=schemas.CardCatalogExport,
    dependencies=[Depends(require_admin)],
)
def export_catalog(response: Response, db: Session = Depends(get_db)):
    """Export the full card_catalog table as JSON -- the DB is the source
    of truth, so this is how to get an up-to-date copy of that metadata.
    Each card also carries its card_catalog_variants rows (variant_type +
    per-language scan paths) and its own image_path_fr."""
    logger.info("Catalog export: requested")
    response.headers["Content-Disposition"] = "attachment; filename=cards_metadata.json"

    rows = (
        db.query(models.CardCatalog)
        .options(selectinload(models.CardCatalog.variants))
        .order_by(models.CardCatalog.id)
        .all()
    )
    logger.info("Catalog export: fetched %d card(s)", len(rows))

    export = schemas.CardCatalogExport(
        total_cards=len(rows),
        cards=[
            schemas.CardCatalogExportItem(
                pokemon_name=row.name,
                details=row.details,
                display_name=row.display_name,
                set_name=row.set_name,
                set_name_fr=row.set_name_fr,
                set_code=row.set_code,
                card_number=row.card_number,
                local_path=row.image_path,
                card_page_url=row.source_url,
                supertype=row.supertype,
                rarity=row.rarity,
                series=row.series,
                card_count=row.card_count,
                release_date=row.release_date,
                image_path_fr=row.image_path_fr,
                variants=row.variants,
            )
            for row in rows
        ],
    )

    logger.info("Catalog export: sending cards_metadata.json (%d card(s))", len(rows))
    return export


@router.post("/import/metadata", dependencies=[Depends(require_admin)])
def import_catalog(archive: UploadFile = File(...), db: Session = Depends(get_db)):
    """Merge an exported catalog atomically, preserving existing row IDs."""
    try:
        payload = schemas.CardCatalogExport.model_validate_json(archive.file.read())
    except ValidationError as exc:
        raise HTTPException(400, "Invalid catalog JSON file") from exc
    if payload.total_cards != len(payload.cards):
        raise HTTPException(400, "total_cards does not match the cards array")
    identities, paths = set(), set()
    for item in payload.cards:
        identity = (item.set_code, item.card_number)
        if any(
            not value.strip()
            for value in (item.pokemon_name, item.set_name, *identity, item.local_path)
        ):
            raise HTTPException(
                400, "Card names, set codes, card numbers and paths must not be empty"
            )
        if identity in identities or item.local_path in paths:
            raise HTTPException(
                400, "Duplicate card identity or image path in catalog file"
            )
        identities.add(identity)
        paths.add(item.local_path)
        variants = [v.variant_type for v in item.variants]
        if any(v not in ALL_VARIANT_TYPES for v in variants) or len(variants) != len(
            set(variants)
        ):
            raise HTTPException(400, "Invalid or duplicate print variant")
    key = "import_metadata"
    if not step_progress.try_start(key):
        raise HTTPException(409, "A conflicting catalog refresh is already in progress")
    created = updated = 0
    try:
        existing = (
            db.query(models.CardCatalog)
            .options(selectinload(models.CardCatalog.variants))
            .all()
        )
        by_identity = {}
        by_path = {row.image_path: row for row in existing}
        for row in existing:
            identity = (row.set_code, row.card_number)
            if identity in by_identity and identity in identities:
                raise HTTPException(400, "Ambiguous card identity in existing catalog")
            by_identity[identity] = row
        for item in payload.cards:
            row = by_identity.get((item.set_code, item.card_number))
            owner = by_path.get(item.local_path)
            if owner is not None and owner is not row:
                raise HTTPException(400, "Image path belongs to another catalog card")
            if row is None:
                row = models.CardCatalog(display_name=item.pokemon_name)
                db.add(row)
                created += 1
            else:
                updated += 1
                if row.image_path != item.local_path:
                    row.image_embedding = None
                if row.image_path_fr != item.image_path_fr:
                    row.image_embedding_fr = None
            row.name = item.pokemon_name
            if "details" in item.model_fields_set:
                row.details = item.details
            if "display_name" in item.model_fields_set:
                row.display_name = item.display_name or item.pokemon_name
            row.image_path = item.local_path
            row.source_url = item.card_page_url
            for field in (
                "set_name",
                "set_name_fr",
                "set_code",
                "card_number",
                "supertype",
                "rarity",
                "series",
                "card_count",
                "release_date",
                "image_path_fr",
            ):
                setattr(row, field, getattr(item, field))
            by_variant = {v.variant_type: v for v in row.variants}
            for variant in item.variants:
                target = by_variant.get(variant.variant_type)
                if target is None:
                    target = models.CardCatalogVariant(
                        variant_type=variant.variant_type
                    )
                    row.variants.append(target)
                target.image_path_fr = variant.image_path_fr
                target.image_path_us = variant.image_path_us
        db.commit()
    except Exception as exc:
        db.rollback()
        step_progress.fail(key, "Catalog import failed")
        if isinstance(exc, IntegrityError):
            raise HTTPException(
                400, "Catalog data conflicts with existing records"
            ) from exc
        raise
    step_progress.finish(key, created=created, updated=updated)
    clip_embed.reload(db)
    return {"created": created, "updated": updated}


def _archive_path_is_selected(
    path: Path,
    *,
    french: bool,
    english: bool,
    standard: bool,
    variants: bool,
    logos: bool,
    symbols: bool,
    set_codes: set[str] | None = None,
) -> bool:
    """Whether a data-relative file belongs in a filtered image archive.

    Standard scans and their sibling thumbnails share the ``_standard_``
    filename marker. Set assets have no ``cards``/``thumbnails`` directory;
    unlabelled symbols are language-neutral. ``set_codes`` limits every asset
    type to the selected sets when supplied.
    """
    if path.parent.name in {"cards", "thumbnails"}:
        if set_codes is not None and path.parent.parent.name not in set_codes:
            return False
        is_english = path.stem.endswith("_EN")
        is_french = path.stem.endswith("_FR")
        if not ((english and is_english) or (french and is_french)):
            return False
        is_standard = "_standard_" in path.stem
        return standard if is_standard else variants

    is_logo = "_logo" in path.stem
    is_symbol = "_symbol" in path.stem
    if not (is_logo or is_symbol):
        return False
    if (is_logo and not logos) or (is_symbol and not symbols):
        return False
    if set_codes is not None and path.parent.name not in set_codes:
        return False
    if path.stem.endswith("_EN"):
        return english
    if path.stem.endswith("_FR"):
        return french
    return True


def _selected_archive_files(
    *,
    french: bool,
    english: bool,
    standard: bool,
    variants: bool,
    logos: bool,
    symbols: bool,
    set_codes: set[str] | None,
):
    """Yield selected files below ``DATA_DIR`` with their archive paths."""
    if not DATA_DIR.is_dir():
        return
    for file_path in DATA_DIR.rglob("*"):
        if file_path.is_file():
            relative_path = file_path.relative_to(DATA_DIR)
            if _archive_path_is_selected(
                relative_path,
                french=french,
                english=english,
                standard=standard,
                variants=variants,
                logos=logos,
                symbols=symbols,
                set_codes=set_codes,
            ):
                yield file_path, relative_path


@router.get("/export/images", dependencies=[Depends(require_admin)])
def export_images(
    french: bool = Query(default=True),
    english: bool = Query(default=True),
    standard: bool = Query(default=True),
    variants: bool = Query(default=True),
    logos: bool = Query(default=True),
    symbols: bool = Query(default=True),
    set_code: list[str] | None = Query(default=None),
):
    """Create a filtered image archive from ``backend/data/``.

    The category and language switches are deliberately also accepted by the
    import endpoint, so a selected archive can be restored partially too.
    Defaults preserve the historical whole-tree export.
    """
    logger.info(
        "Catalog image export: requested (fr=%s en=%s standard=%s variants=%s logos=%s symbols=%s set_codes=%s)",
        french,
        english,
        standard,
        variants,
        logos,
        symbols,
        set_code,
    )

    tmp = tempfile.mkdtemp()
    zip_path = Path(tmp) / "card_images.zip"
    file_count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
        for file_path, relative_path in _selected_archive_files(
            french=french,
            english=english,
            standard=standard,
            variants=variants,
            logos=logos,
            symbols=symbols,
            set_codes=set(set_code) if set_code else None,
        ):
            zf.write(file_path, relative_path)
            file_count += 1

    if file_count == 0:
        shutil.rmtree(tmp, ignore_errors=True)
        logger.warning("Catalog image export: no images found")
        raise HTTPException(404, "No images to export")

    logger.info(
        "Catalog image export: zipped %d file(s) to %s (%d bytes)",
        file_count,
        zip_path,
        zip_path.stat().st_size,
    )

    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename="card_images.zip",
        background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True),
    )


@router.get("/import/images/status", dependencies=[Depends(require_admin)])
def image_import_status():
    return step_progress.get_state("import_images")


@router.post("/import/images", dependencies=[Depends(require_admin)])
def import_images(
    archive: UploadFile = File(...),
    french: bool = Query(default=True),
    english: bool = Query(default=True),
    standard: bool = Query(default=True),
    variants: bool = Query(default=True),
    logos: bool = Query(default=True),
    symbols: bool = Query(default=True),
    set_code: list[str] | None = Query(default=None),
):
    """Import a .zip of backend/data/ (as produced by Export images above)
    directly onto disk -- so a fresh deploy doesn't have to re-run the
    image-scraping refresh steps. Existing files are kept, not overwritten.
    Runs synchronously. After copying, it also resolves temporary catalog
    image paths to the restored files, so a fresh database does not need to
    download the same scans again."""
    if not archive.filename or not archive.filename.endswith(".zip"):
        raise HTTPException(400, "Expected a .zip archive")

    key = "import_images"
    if not step_progress.try_start(key, total_steps=4):
        raise HTTPException(409, "A conflicting catalog refresh is already in progress")
    logger.info("Catalog image import: received archive %r", archive.filename)
    tmp = None
    try:
        tmp = tempfile.mkdtemp()
        step_progress.set_step(key, "extract", "Extracting archive...", 1)
        zip_path = Path(tmp) / "images.zip"
        with zip_path.open("wb") as f:
            shutil.copyfileobj(archive.file, f)

        extract_dir = Path(tmp) / "extracted"
        try:
            with zipfile.ZipFile(zip_path) as zf:
                entries = zf.infolist()
                step_progress.set_sub_progress(key, 0, len(entries))
                for index, entry in enumerate(entries, 1):
                    zf.extract(entry, extract_dir)
                    step_progress.set_sub_progress(key, index, len(entries))
        except zipfile.BadZipFile:
            logger.exception("Catalog image import: not a valid zip archive")
            raise HTTPException(400, "Uploaded file is not a valid zip archive")

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        copied = 0
        skipped = 0
        step_progress.set_step(key, "copy", "Restoring selected files...", 2)
        selected_paths = [
            path
            for path in extract_dir.rglob("*")
            if path.is_file()
            and _archive_path_is_selected(
                path.relative_to(extract_dir),
                french=french,
                english=english,
                standard=standard,
                variants=variants,
                logos=logos,
                symbols=symbols,
                set_codes=set(set_code) if set_code else None,
            )
        ]
        step_progress.set_sub_progress(key, 0, len(selected_paths))
        for index, source_path in enumerate(selected_paths, 1):
            relative_path = source_path.relative_to(extract_dir)
            dest_path = DATA_DIR / relative_path
            if dest_path.exists():
                skipped += 1
            else:
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_path, dest_path)
                copied += 1
            step_progress.set_sub_progress(key, index, len(selected_paths))

        logger.info(
            "Catalog image import: copied %d file(s), %d already present",
            copied,
            skipped,
        )

        db = SessionLocal()
        try:
            step_progress.set_step(key, "link", "Reconnecting catalog images...", 3)
            linked = _link_imported_images(
                db,
                DATA_DIR,
                on_progress=lambda done, total: step_progress.set_sub_progress(
                    key, done, total
                ),
            )
            step_progress.set_step(
                key, "reload", "Updating CLIP embeddings and index...", 4
            )
            clip_embed.reload(
                db,
                data_dir=DATA_DIR,
                on_progress=lambda done, total: step_progress.set_sub_progress(
                    key, done, total
                ),
            )
        finally:
            db.close()

        step_progress.finish(key, copied=copied, skipped=skipped, linked=linked)
        return {
            "status": "done",
            "copied": copied,
            "skipped": skipped,
            "linked": linked,
        }
    except Exception:
        step_progress.fail(key, "Image import failed, check server logs")
        raise
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def _link_imported_images(
    db: Session,
    data_dir: Path,
    on_progress: Callable[[int, int], None] | None = None,
) -> int:
    """Fill missing/pending catalog scan paths that are present in *data_dir*.

    Image archives contain only files, while a new HTML import creates rows
    with ``__pending__`` standard paths. Filename construction is shared with
    the scraper, making archive restoration deterministic without changing
    any already-resolved database path.
    """
    linked = 0
    rows = db.query(models.CardCatalog).options(
        selectinload(models.CardCatalog.variants)
    )
    total = rows.count() if on_progress else 0
    if on_progress:
        on_progress(0, total)
    for index, row in enumerate(rows, 1):
        standard = next(
            (variant for variant in row.variants if variant.variant_type == "standard"),
            None,
        )
        source_url_en = standard.source_url_en if standard else row.source_url
        source_url_fr = standard.source_url_fr if standard else None

        if row.image_path.startswith("__pending__/") and source_url_en:
            path = image_path_for(row, data_dir, source_url_en, "standard", "en")
            if path.is_file():
                row.image_path = str(path.relative_to(data_dir))
                linked += 1
        if row.image_path_fr is None and source_url_fr:
            path = image_path_for(row, data_dir, source_url_fr, "standard", "fr")
            if path.is_file():
                row.image_path_fr = str(path.relative_to(data_dir))
                linked += 1

        if use_energies_french_fallback(row):
            linked += 1

        for variant in row.variants:
            if variant.variant_type == "standard":
                continue
            if variant.image_path_us is None and variant.source_url_en:
                path = image_path_for(
                    row, data_dir, variant.source_url_en, variant.variant_type, "en"
                )
                if path.is_file():
                    variant.image_path_us = str(path.relative_to(data_dir))
                    linked += 1
            if variant.image_path_fr is None and variant.source_url_fr:
                path = image_path_for(
                    row, data_dir, variant.source_url_fr, variant.variant_type, "fr"
                )
                if path.is_file():
                    variant.image_path_fr = str(path.relative_to(data_dir))
                    linked += 1

        if on_progress:
            on_progress(index, total)

    db.commit()
    logger.info("Catalog image import: linked %d catalog image path(s)", linked)
    return linked


def _refresh_import_html(db: Session, key: str) -> dict:
    sets_processed, cards_upserted = html_import.import_html(db)
    logger.info(
        "Catalog refresh (import_html): processed %d set(s), upserted %d card(s)",
        sets_processed,
        cards_upserted,
    )
    return {"sets_processed": sets_processed, "cards_upserted": cards_upserted}


def _refresh_scrape_images(
    db: Session,
    key: str,
    on_standard_image_saved: Callable[[Path], None] | None = None,
    progress_keys: tuple[str, ...] | None = None,
) -> dict:
    progress_keys = progress_keys or (key,)

    def report_progress(done: int, total: int) -> None:
        for progress_key in progress_keys:
            step_progress.set_sub_progress(progress_key, done, total)

    updated = scrape_images(
        db,
        DATA_DIR,
        on_standard_image_saved=on_standard_image_saved,
        on_progress=report_progress,
    )
    logger.info("Catalog refresh (scrape_images): downloaded %d image(s)", updated)
    return {"images_downloaded": updated}


def _refresh_generate_thumbnails(db: Session, key: str) -> dict:
    generated, _ = backfill_catalog_thumbnails(
        db,
        DATA_DIR,
        on_progress=lambda done, total: step_progress.set_sub_progress(
            key, done, total
        ),
    )
    logger.info(
        "Catalog refresh (generate_thumbnails): generated %d thumbnail(s)", generated
    )
    return {"thumbnails_generated": generated}


def _run_parallel_image_thumbnail_steps() -> (
    tuple[dict, dict, Exception | None, Exception | None]
):
    """Download scans and create their thumbnails concurrently.

    The downloader publishes each standard scan only after its bytes are on
    disk. The thumbnail worker consumes that stream, then makes one final
    database-backed catch-up pass for any scan that predated this run.
    Separate sessions and threads mean either worker can keep going if the
    other encounters an error.
    """
    saved_images: queue.Queue[Path | None] = queue.Queue()
    image_result: dict = {}
    thumbnail_result: dict = {}
    image_error: Exception | None = None
    thumbnail_error: Exception | None = None

    def download() -> None:
        nonlocal image_result, image_error
        db = SessionLocal()
        try:
            image_result = _refresh_scrape_images(
                db,
                "scrape_images",
                on_standard_image_saved=saved_images.put,
                progress_keys=("scrape_images", "__all__"),
            )
        except Exception as exc:
            image_error = exc
            logger.exception("Catalog image download worker failed")
        finally:
            db.close()
            saved_images.put(None)

    def generate() -> None:
        nonlocal thumbnail_result, thumbnail_error
        generated = 0
        try:
            while (source_path := saved_images.get()) is not None:
                dest_path = source_path.parent.parent / "thumbnails" / source_path.name
                if generate_thumbnail_if_missing(source_path, dest_path):
                    generated += 1
            db = SessionLocal()
            try:
                catchup, _ = backfill_catalog_thumbnails(db, DATA_DIR)
                generated += catchup
            finally:
                db.close()
            thumbnail_result = {"thumbnails_generated": generated}
        except Exception as exc:
            thumbnail_error = exc
            logger.exception("Catalog thumbnail worker failed")

    image_thread = threading.Thread(target=download, daemon=True)
    thumbnail_thread = threading.Thread(target=generate, daemon=True)
    image_thread.start()
    thumbnail_thread.start()
    image_thread.join()
    thumbnail_thread.join()
    return image_result, thumbnail_result, image_error, thumbnail_error


def _refresh_scrape_logos_symbols(db: Session, key: str) -> dict:
    sets_updated = scrape_logos_symbols(DATA_DIR)
    logger.info(
        "Catalog refresh (scrape_logos_symbols): %d set(s) updated", sets_updated
    )
    return {"set_logos_updated": sets_updated}


def _refresh_download_variant_icons(db: Session, key: str) -> dict:
    return download_variant_icons(DATA_DIR)


def _refresh_update_embeddings(
    db: Session, key: str, progress_keys: tuple[str, ...] | None = None
) -> dict:
    """Backfills card_catalog.image_embedding/image_embedding_fr for any row
    still missing one -- run last so it picks up every image landed by the
    earlier steps, then rebuilds the in-memory embedding matrices the Card
    Scan feature's recognition match compares against."""
    progress_keys = progress_keys or (key,)

    def report_progress(done: int, total: int) -> None:
        for progress_key in progress_keys:
            step_progress.set_sub_progress(progress_key, done, total)

    embeddings_added = clip_embed.backfill_missing_embeddings(
        db,
        DATA_DIR,
        on_progress=report_progress,
    )
    clip_embed.reload(db)
    logger.info(
        "Catalog refresh (update_embeddings): computed %d new CLIP embedding(s)",
        embeddings_added,
    )
    return {"embeddings_added": embeddings_added}


# Ordered registry of every independently-triggerable refresh step -- drives
# both POST /refresh/steps/{step_key} (one step alone) and the "run all"
# combo job below: import the DATA/ HTML, then download scans and generate
# standard-scan thumbnails concurrently; logos/symbols and CLIP embeddings
# follow once both workers finish.
def _refresh_card_details(db: Session, key: str) -> dict:
    def progress(done, total):
        step_progress.set_sub_progress(key, done, total)
        if key != "__all__" and step_progress.is_running("__all__"):
            step_progress.set_sub_progress("__all__", done, total)

    return card_details.import_details(db, DATA_DIR, progress)


REFRESH_STEPS: dict[str, tuple[str, Callable[[Session, str], dict]]] = {
    "import_html": ("Importing DATA/ HTML into the catalog", _refresh_import_html),
    "import_card_details": (
        "Importing main-set card details from TCGdex",
        _refresh_card_details,
    ),
    "scrape_images": (
        "Downloading card images (all variants/languages)",
        _refresh_scrape_images,
    ),
    "generate_thumbnails": (
        "Generating missing standard-scan thumbnails",
        _refresh_generate_thumbnails,
    ),
    "scrape_logos_symbols": (
        "Downloading set logos/symbols",
        _refresh_scrape_logos_symbols,
    ),
    "download_variant_icons": (
        "Downloading original variant symbols",
        _refresh_download_variant_icons,
    ),
    "update_embeddings": (
        "Computing CLIP image embeddings for image matching",
        _refresh_update_embeddings,
    ),
}


def _run_refresh_step_job(step_key: str) -> None:
    """Runs one standalone refresh step in a background thread with its own
    DB session, reporting progress into step_progress so
    GET /refresh/steps/{step_key}/status can be polled from the request that
    kicked it off."""
    db = SessionLocal()
    try:
        _, step_fn = REFRESH_STEPS[step_key]
        result = step_fn(db, step_key)
        step_progress.finish(step_key, **result)
    except Exception:
        logger.exception("Catalog refresh step %r: failed", step_key)
        step_progress.fail(step_key, "Catalog refresh step failed, check server logs")
    finally:
        db.close()


def _run_refresh_job() -> None:
    """Runs refresh steps in a background thread. Image downloading and
    thumbnail generation share the middle phase concurrently; every other
    step waits for that phase to finish."""
    db = SessionLocal()
    try:
        aggregate: dict = {}
        for i, (key, (label, step_fn)) in enumerate(REFRESH_STEPS.items(), 1):
            if key == "generate_thumbnails":
                # This is run alongside scrape_images below, not as a later
                # sequential job.
                continue
            step_progress.set_step("__all__", key, label, i)
            step_progress.begin_substep(key)
            if key == "scrape_images":
                thumbnail_label, _ = REFRESH_STEPS["generate_thumbnails"]
                step_progress.begin_substep("generate_thumbnails")
                image_result, thumbnail_result, image_error, thumbnail_error = (
                    _run_parallel_image_thumbnail_steps()
                )
                if image_error:
                    step_progress.fail_substep(key, "Step failed, check server logs")
                else:
                    step_progress.finish_substep(key, **image_result)
                    aggregate.update(image_result)
                # Record the thumbnail phase in combo progress too, even
                # though its worker was already running concurrently.
                step_progress.set_step(
                    "__all__", "generate_thumbnails", thumbnail_label, i + 1
                )
                if thumbnail_error:
                    step_progress.fail_substep(
                        "generate_thumbnails", "Step failed, check server logs"
                    )
                else:
                    step_progress.finish_substep(
                        "generate_thumbnails", **thumbnail_result
                    )
                    aggregate.update(thumbnail_result)
                if image_error or thumbnail_error:
                    raise image_error or thumbnail_error
                continue
            try:
                if key == "update_embeddings":
                    result = _refresh_update_embeddings(
                        db, key, progress_keys=(key, "__all__")
                    )
                else:
                    result = step_fn(db, key)
            except Exception:
                step_progress.fail(key, "Step failed, check server logs")
                raise
            step_progress.finish_substep(key, **result)
            aggregate.update(result)
        step_progress.finish("__all__", **aggregate)
    except Exception:
        logger.exception("Catalog refresh: job failed")
        step_progress.fail("__all__", "Catalog refresh failed, check server logs")
    finally:
        db.close()


@router.post("/refresh", dependencies=[Depends(require_admin)])
def refresh_catalog():
    """Kicks off the full refresh (every step in REFRESH_STEPS, in order) in
    a background thread and returns immediately; poll GET /refresh/status
    for progress. Each step is also runnable on its own via
    POST /refresh/steps/{step_key}."""
    if not step_progress.try_start("__all__", total_steps=len(REFRESH_STEPS)):
        raise HTTPException(409, "A catalog refresh is already in progress")
    threading.Thread(target=_run_refresh_job, daemon=True).start()
    return {"status": "started"}


@router.get("/refresh/status")
def refresh_status():
    return step_progress.get_state("__all__")


@router.post("/refresh/steps/{step_key}", dependencies=[Depends(require_admin)])
def refresh_step(step_key: str):
    """Kicks off one refresh step on its own (see REFRESH_STEPS) in a
    background thread and returns immediately; poll
    GET /refresh/steps/{step_key}/status for progress. The full refresh and
    metadata import remain exclusive; compatible asset jobs may overlap."""
    if step_key not in REFRESH_STEPS:
        raise HTTPException(404, f"Unknown refresh step: {step_key}")
    if not step_progress.try_start(step_key):
        raise HTTPException(409, "A conflicting catalog refresh is already in progress")
    threading.Thread(
        target=_run_refresh_step_job, args=(step_key,), daemon=True
    ).start()
    return {"status": "started"}


@router.get("/refresh/steps/{step_key}/status")
def refresh_step_status(step_key: str):
    if step_key not in REFRESH_STEPS:
        raise HTTPException(404, f"Unknown refresh step: {step_key}")
    return step_progress.get_state(step_key)


@router.get("/stats")
def catalog_stats(db: Session = Depends(get_db)):
    """Per-category counts for the Catalog Management page, computed on
    demand (cheap enough at this scale not to need caching)."""
    total_cards = db.query(func.count(models.CardCatalog.id)).scalar()
    total_sets = db.query(func.count(distinct(models.CardCatalog.set_code))).scalar()
    variant_counts = dict(
        db.query(
            models.CardCatalogVariant.variant_type,
            func.count(models.CardCatalogVariant.id),
        )
        .group_by(models.CardCatalogVariant.variant_type)
        .all()
    )
    distinct_card_names = db.query(
        func.count(distinct(models.CardCatalog.name))
    ).scalar()
    return {
        "total_cards": total_cards,
        "total_sets": total_sets,
        "variant_counts": variant_counts,
        "distinct_card_names": distinct_card_names,
    }


@router.get("/export/embeddings", dependencies=[Depends(require_admin)])
def export_embeddings(db: Session = Depends(get_db)):
    """Bundles every computed card_catalog.image_embedding/image_embedding_fr
    into a single card_embeddings.npz (numpy's compressed-archive format) and
    streams it back for download -- the counterpart to
    POST /api/catalog/import/embeddings, so a CLIP backfill computed once
    doesn't need to be re-run from scratch on every fresh checkout/deploy.

    Keyed by image_path (the card's stable English scan path), not
    card_catalog.id, so an import matches correctly even against a database
    where the same cards have different auto-increment ids."""
    en_rows = (
        db.query(models.CardCatalog.image_path, models.CardCatalog.image_embedding)
        .filter(models.CardCatalog.image_embedding.isnot(None))
        .all()
    )
    fr_rows = (
        db.query(models.CardCatalog.image_path, models.CardCatalog.image_embedding_fr)
        .filter(models.CardCatalog.image_embedding_fr.isnot(None))
        .all()
    )
    if not en_rows and not fr_rows:
        raise HTTPException(
            404, "No embeddings to export -- run Update CLIP embeddings first"
        )

    tmp = tempfile.mkdtemp()
    npz_path = Path(tmp) / "card_embeddings.npz"
    np.savez_compressed(
        npz_path,
        paths_en=np.array([path for path, _ in en_rows], dtype=object),
        embeddings_en=(
            np.array([emb for _, emb in en_rows], dtype=np.float32)
            if en_rows
            else np.zeros((0, 0), dtype=np.float32)
        ),
        paths_fr=np.array([path for path, _ in fr_rows], dtype=object),
        embeddings_fr=(
            np.array([emb for _, emb in fr_rows], dtype=np.float32)
            if fr_rows
            else np.zeros((0, 0), dtype=np.float32)
        ),
    )
    logger.info(
        "Embeddings export: %d EN, %d FR embedding(s) written to %s",
        len(en_rows),
        len(fr_rows),
        npz_path,
    )
    return FileResponse(
        npz_path,
        media_type="application/octet-stream",
        filename="card_embeddings.npz",
        background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True),
    )


@router.post("/import/embeddings", dependencies=[Depends(require_admin)])
def import_embeddings(archive: UploadFile = File(...)):
    """Import a card_embeddings.npz, as produced by Export embeddings above.
    Matches each entry by image_path, and always overwrites (unlike
    backfill_missing_embeddings(), which only ever fills in NULLs). A path
    with no matching card_catalog row is silently skipped and counted."""
    if not archive.filename or not archive.filename.endswith(".npz"):
        raise HTTPException(400, "Expected a .npz archive")

    logger.info("Embeddings import: received archive %r", archive.filename)
    try:
        data = np.load(io.BytesIO(archive.file.read()), allow_pickle=True)
    except Exception:
        logger.exception("Embeddings import: uploaded file is not a valid .npz archive")
        raise HTTPException(400, "Uploaded file is not a valid .npz archive")

    for required in ("paths_en", "embeddings_en", "paths_fr", "embeddings_fr"):
        if required not in data:
            raise HTTPException(400, f"Archive is missing the '{required}' array")

    db = SessionLocal()
    try:
        path_to_id = dict(
            db.query(models.CardCatalog.image_path, models.CardCatalog.id).all()
        )
        en_updated, en_skipped = _apply_embedding_import(
            db, path_to_id, data["paths_en"], data["embeddings_en"], "image_embedding"
        )
        fr_updated, fr_skipped = _apply_embedding_import(
            db,
            path_to_id,
            data["paths_fr"],
            data["embeddings_fr"],
            "image_embedding_fr",
        )
        clip_embed.reload(db)
        logger.info(
            "Embeddings import: linked %d EN (%d skipped), %d FR (%d skipped)",
            en_updated,
            en_skipped,
            fr_updated,
            fr_skipped,
        )
        return {
            "status": "done",
            "en_updated": en_updated,
            "en_skipped": en_skipped,
            "fr_updated": fr_updated,
            "fr_skipped": fr_skipped,
        }
    finally:
        db.close()


def _apply_embedding_import(
    db: Session,
    path_to_id: dict[str, int],
    paths: np.ndarray,
    embeddings: np.ndarray,
    column: str,
) -> tuple[int, int]:
    """Bulk-writes one language's embeddings from an import archive onto
    card_catalog, matched by image_path -> id via the pre-fetched
    path_to_id map (one query total, not one per row). Returns (updated,
    skipped) -- skipped counts paths with no matching card_catalog row."""
    mappings = []
    skipped = 0
    for path, embedding in zip(paths, embeddings, strict=True):
        catalog_id = path_to_id.get(str(path))
        if catalog_id is None:
            skipped += 1
            continue
        mappings.append({"id": catalog_id, column: embedding.tolist()})
    if mappings:
        db.bulk_update_mappings(models.CardCatalog, mappings)
        db.commit()
    return len(mappings), skipped


@router.get("/{catalog_id}/deck-usage", response_model=schemas.CardCatalogDeckUsage)
def get_catalog_card_deck_usage(
    catalog_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Which of the current user's decks reference this catalog card --
    powers the "used in decks" section of the shared app-card-detail modal
    from any page (Browse, Collection, Set detail), not just Collection.
    `allocated_decks` mirrors routers/decks.py::_allocated_decks_for, scoped
    to whichever owned `cards` row (if any) this user has for this catalog
    card; `phantom_decks` is a separate catalog_id-keyed lookup since
    phantom rows don't require owning the card. Registered before the
    catch-all GET /{catalog_id} below so this path isn't shadowed."""
    owned_card = (
        db.query(models.Card)
        .filter(
            models.Card.catalog_id == catalog_id,
            models.Card.user_id == current_user.id,
        )
        .first()
    )
    allocated_decks: list[schemas.CardDeckUsage] = []
    if owned_card:
        rows = (
            db.query(models.Deck.id, models.Deck.name, models.DeckCard.quantity_in_deck)
            .join(models.DeckCard, models.DeckCard.deck_id == models.Deck.id)
            .filter(models.DeckCard.card_id == owned_card.id)
            .all()
        )
        allocated_decks = [
            schemas.CardDeckUsage(
                deck_id=deck_id, deck_name=deck_name, quantity_in_deck=qty
            )
            for deck_id, deck_name, qty in rows
        ]

    phantom_rows = (
        db.query(models.Deck.id, models.Deck.name, models.DeckCard.quantity_in_deck)
        .join(models.DeckCard, models.DeckCard.deck_id == models.Deck.id)
        .filter(
            models.DeckCard.catalog_id == catalog_id,
            models.Deck.deck_type == "phantom",
            models.Deck.user_id == current_user.id,
        )
        .all()
    )
    phantom_decks = [
        schemas.CardDeckUsage(
            deck_id=deck_id, deck_name=deck_name, quantity_in_deck=qty
        )
        for deck_id, deck_name, qty in phantom_rows
    ]

    return schemas.CardCatalogDeckUsage(
        allocated_decks=allocated_decks, phantom_decks=phantom_decks
    )


@router.get(
    "/{catalog_id}/variants", response_model=list[schemas.CardCatalogVariantOut]
)
def get_catalog_card_variants(catalog_id: int, db: Session = Depends(get_db)):
    """Which print variants this catalog card comes in (standard/reverse
    always included, plus any scraped ball-pattern variants). Registered
    before the catch-all GET /{catalog_id} below so this path isn't
    shadowed."""
    return (
        db.query(models.CardCatalogVariant)
        .filter(models.CardCatalogVariant.card_catalog_id == catalog_id)
        .order_by(variant_order_expr(models.CardCatalogVariant.variant_type))
        .all()
    )


@router.get("/{catalog_id}", response_model=schemas.CardCatalogOut)
def get_catalog_card(
    catalog_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """A single catalog card's full details. Registered last so this
    catch-all path parameter can never shadow one of this router's literal
    GET routes above (/export, /sets, /rarities, etc.)."""
    row = db.get(models.CardCatalog, catalog_id)
    if not row:
        raise HTTPException(status_code=404, detail="Card not found")
    return _catalog_out(row, current_user.language)
