import json
import logging

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from core.auth import get_current_user, require_auth
from core.database import get_db
from domains.catalog.refresh.energy_names import is_basic_energy
from domains.decks import conversion as decklist_convert
from domains.shared import card_variants, models, schemas
from domains.shared.image_lang import (
    resolve_display_name,
    resolve_image_path,
    resolve_set_name,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/decks", tags=["decks"], dependencies=[Depends(require_auth)]
)

MAX_DECK_SIZE = 60
MAX_COPIES_PER_CARD = 4


def _is_basic_energy(catalog_card: models.CardCatalog) -> bool:
    return is_basic_energy(catalog_card.name)


def _log_deck_history(
    db: Session,
    deck_id: int,
    action: str,
    detail: str | None = None,
    old_value: str | None = None,
    new_value: str | None = None,
    variant_type: str | None = None,
) -> None:
    db.add(
        models.DeckHistory(
            deck_id=deck_id,
            action=action,
            detail=detail,
            old_value=old_value,
            new_value=new_value,
            variant_type=variant_type,
        )
    )


def _allocated_for(db: Session, card_id: int, variant_type: str | None = None) -> int:
    """Total quantity_in_deck allocated to `card_id` across every deck. Pass
    `variant_type` to scope this to a single print variant's own allocation
    instead of the card-wide total -- see documentation/data-model.md's
    "Variant-aware deck allocation"."""
    query = db.query(
        func.coalesce(func.sum(models.DeckCard.quantity_in_deck), 0)
    ).filter(models.DeckCard.card_id == card_id)
    if variant_type is not None:
        query = query.filter(models.DeckCard.variant_type == variant_type)
    return query.scalar()


def _card_total_in_deck(db: Session, deck_id: int, card_id: int) -> int:
    """Sum of quantity_in_deck across every variant row this card holds in one
    deck -- the 4-copies-per-card cap is a card-level rule, not per-variant
    (a deck holding 2 standard + 2 reverse of the same card is still at the
    cap)."""
    return (
        db.query(func.coalesce(func.sum(models.DeckCard.quantity_in_deck), 0))
        .filter(models.DeckCard.deck_id == deck_id, models.DeckCard.card_id == card_id)
        .scalar()
    )


def _allocated_decks_for(
    db: Session, card_id: int, variant_type: str | None = None
) -> list[schemas.CardDeckUsage]:
    """Which real normal decks currently hold copies of the owned card
    `card_id`, and how many -- lets a phantom deck's want-list explain where
    an owned card's copies actually are, since `_allocated_for` only returns
    the total. Pass `variant_type` to scope this to one print variant."""
    query = (
        db.query(models.Deck.id, models.Deck.name, models.DeckCard.quantity_in_deck)
        .join(models.DeckCard, models.DeckCard.deck_id == models.Deck.id)
        .filter(models.DeckCard.card_id == card_id)
    )
    if variant_type is not None:
        query = query.filter(models.DeckCard.variant_type == variant_type)
    rows = query.all()
    return [
        schemas.CardDeckUsage(
            deck_id=deck_id, deck_name=deck_name, quantity_in_deck=qty
        )
        for deck_id, deck_name, qty in rows
    ]


def _variant_quantity(card: models.Card, variant_type: str) -> int:
    """Quantity owned of one of `card`'s print variants -- 0 if that variant
    isn't owned at all."""
    for vq in card.variant_quantities:
        if vq.variant_type == variant_type:
            return vq.quantity
    return 0


def _recompute_has_wdc_cards(db: Session, deck_id: int) -> None:
    """Refreshes `decks.has_wdc_cards`: true if any of the deck's cards belong
    to a WDC catalog set (`card_catalog.series == 'World Championships'`) --
    see documentation/data-model.md's `decks.has_wdc_cards`. Call after any
    deck_cards mutation for this deck (add/remove/import/copy/paste); not
    needed for a pure quantity_in_deck change, since that never changes which
    catalog cards are in the deck."""
    has_wdc_normal = (
        db.query(models.DeckCard)
        .join(models.Card, models.DeckCard.card_id == models.Card.id)
        .join(models.CardCatalog, models.Card.catalog_id == models.CardCatalog.id)
        .filter(
            models.DeckCard.deck_id == deck_id,
            models.CardCatalog.series == "World Championships",
        )
        .first()
        is not None
    )
    has_wdc_phantom = (
        db.query(models.DeckCard)
        .join(models.CardCatalog, models.DeckCard.catalog_id == models.CardCatalog.id)
        .filter(
            models.DeckCard.deck_id == deck_id,
            models.CardCatalog.series == "World Championships",
        )
        .first()
        is not None
    )
    deck = db.get(models.Deck, deck_id)
    deck.has_wdc_cards = has_wdc_normal or has_wdc_phantom


def _deck_total(db: Session, deck_id: int) -> int:
    return (
        db.query(func.coalesce(func.sum(models.DeckCard.quantity_in_deck), 0))
        .filter(models.DeckCard.deck_id == deck_id)
        .scalar()
    )


def _poster_cards(
    db: Session, deck_id: int, language: str | None = None
) -> list[schemas.DeckCardOut]:
    """Up to 3 deck_cards rows with a poster_slot set, in slot order -- the
    deck's user-picked "poster" cards. See documentation/features.md's
    "Poster cards"."""
    deck_cards = (
        db.query(models.DeckCard)
        .filter(
            models.DeckCard.deck_id == deck_id,
            models.DeckCard.poster_slot.isnot(None),
        )
        .options(
            joinedload(models.DeckCard.card).joinedload(models.Card.catalog_card),
            joinedload(models.DeckCard.catalog_card),
        )
        .order_by(models.DeckCard.poster_slot)
        .all()
    )
    return [_to_deck_card_out(db, dc, language) for dc in deck_cards]


def _to_deck_out(
    db: Session, deck: models.Deck, language: str | None = None
) -> schemas.DeckOut:
    return schemas.DeckOut(
        id=deck.id,
        name=deck.name,
        description=deck.description,
        deck_type=deck.deck_type,
        has_wdc_cards=deck.has_wdc_cards,
        created_at=deck.created_at,
        total_cards=_deck_total(db, deck.id),
        poster_cards=_poster_cards(db, deck.id, language),
    )


def _catalog_card_for(deck_card: models.DeckCard) -> models.CardCatalog:
    """The card_catalog row backing a deck_cards row, whichever of
    card_id/catalog_id it's keyed by."""
    return (
        deck_card.card.catalog_card
        if deck_card.card_id is not None
        else (deck_card.catalog_card)
    )


def _owned_card_for(db: Session, user_id: int, catalog_id: int) -> models.Card | None:
    return (
        db.query(models.Card)
        .filter(models.Card.user_id == user_id, models.Card.catalog_id == catalog_id)
        .first()
    )


def _owned_and_available_for(
    db: Session, card: models.Card | None, variant_type: str
) -> tuple[int, int]:
    """(owned, available) for a phantom deck row's catalog card, scoped to the
    row's own `variant_type` (which print is wanted): `owned` is the user's
    owned quantity of that specific variant (0 if unowned/not in that
    variant); `available` is that quantity minus whatever's already allocated
    (card_id+variant_type-linked) to the user's other normal decks -- the
    same "available" concept normal decks use, just surfaced here too since a
    phantom want-list needs to know which owned copies of that variant are
    actually free to use for it. Both are 0 if the user doesn't own the card
    in that variant at all."""
    if not card:
        return 0, 0
    total = _variant_quantity(card, variant_type)
    allocated = _allocated_for(db, card.id, variant_type)
    return total, max(total - allocated, 0)


def _to_deck_card_out(
    db: Session, deck_card: models.DeckCard, language: str | None = None
) -> schemas.DeckCardOut:
    """image_path is resolved to the viewer's language (image_lang.py) --
    DeckCardOut is a display response, never round-tripped as an import
    identifier (DeckExportCardItem/DeckExportDraftEntry are the separate,
    set-code/card-number export schemas used for deck export/import)."""
    if deck_card.card_id is not None:
        card = deck_card.card
        variant_quantity = _variant_quantity(card, deck_card.variant_type)
        allocated = _allocated_for(db, card.id, deck_card.variant_type)
        return schemas.DeckCardOut(
            id=deck_card.id,
            card_id=card.id,
            catalog_id=card.catalog_id,
            variant_type=deck_card.variant_type,
            quantity_in_deck=deck_card.quantity_in_deck,
            name=resolve_display_name(card.catalog_card, language),
            set_name=resolve_set_name(card.catalog_card, language),
            image_path=resolve_image_path(card.catalog_card, language),
            available=variant_quantity - allocated,
            owned=None,
            supertype=card.catalog_card.supertype,
        )

    catalog_card = deck_card.catalog_card
    owned_card = _owned_card_for(db, deck_card.deck.user_id, catalog_card.id)
    owned, available = _owned_and_available_for(db, owned_card, deck_card.variant_type)
    allocated_decks = (
        _allocated_decks_for(db, owned_card.id, deck_card.variant_type)
        if owned_card
        else []
    )
    return schemas.DeckCardOut(
        id=deck_card.id,
        card_id=None,
        catalog_id=catalog_card.id,
        variant_type=deck_card.variant_type,
        quantity_in_deck=deck_card.quantity_in_deck,
        name=resolve_display_name(catalog_card, language),
        set_name=resolve_set_name(catalog_card, language),
        image_path=resolve_image_path(catalog_card, language),
        available=available,
        owned=owned,
        allocated_decks=allocated_decks,
        supertype=catalog_card.supertype,
    )


def _to_deck_detail_out(
    db: Session, deck: models.Deck, language: str | None = None
) -> schemas.DeckDetailOut:
    base = _to_deck_out(db, deck, language)
    deck_cards = (
        db.query(models.DeckCard)
        .filter(models.DeckCard.deck_id == deck.id)
        .options(
            joinedload(models.DeckCard.card).joinedload(models.Card.catalog_card),
            joinedload(models.DeckCard.catalog_card),
        )
        .all()
    )
    return schemas.DeckDetailOut(
        **base.model_dump(),
        cards=[_to_deck_card_out(db, dc, language) for dc in deck_cards],
    )


def _parse_decklist_matched_entries(
    db: Session, decklist_text: str | None
) -> dict[int, int]:
    """catalog_id -> total requested quantity, from the matched entries of a
    pasted decklist (tcgplayer/PTCGL or Cardmarket format, auto-detected).
    Unmatched lines are dropped; multiple lines matching the same catalog
    card are summed into one entry. Returns {} if there's no text or the
    format can't be detected -- the caller should then proceed as if no
    paste text had been given, not error."""
    if not decklist_text or not decklist_text.strip():
        return {}
    detected = decklist_convert.detect_format(decklist_text)
    if detected is None:
        return {}
    if detected == "tcgplayer":
        entries = decklist_convert.parse_tcgplayer(db, decklist_text)
    else:
        entries = decklist_convert.parse_cardmarket(db, decklist_text)

    totals: dict[int, int] = {}
    for entry in entries:
        if not entry.matched or entry.catalog_id is None:
            continue
        totals[entry.catalog_id] = totals.get(entry.catalog_id, 0) + entry.quantity
    return totals


def _resolve_normal_paste_entries(
    db: Session, user_id: int, catalog_totals: dict[int, int]
) -> tuple[list[tuple[models.Card, int]], int]:
    """Validates matched paste entries for a normal deck exactly like
    import_deck's per-card checks (must be owned, MAX_COPIES_PER_CARD unless
    basic energy, available quantity) -- all-or-nothing, raising a 400
    naming the offending card on the first violation. Returns the resolved
    (card, quantity) pairs and their total, for the caller to also check
    against MAX_DECK_SIZE. Decklist-paste text carries no variant info, so
    every paste-resolved card always targets the `standard` variant -- see
    documentation/features.md's "Deck Management" carve-out."""
    resolved: list[tuple[models.Card, int]] = []
    deck_total = 0
    for catalog_id, quantity_in_deck in catalog_totals.items():
        catalog_card = db.get(models.CardCatalog, catalog_id)
        if catalog_card is None:
            continue

        card = (
            db.query(models.Card)
            .filter(
                models.Card.user_id == user_id, models.Card.catalog_id == catalog_id
            )
            .first()
        )
        if not card:
            raise HTTPException(
                status_code=400,
                detail=f'Card "{catalog_card.name}" is not in your collection',
            )

        if quantity_in_deck > MAX_COPIES_PER_CARD and not _is_basic_energy(
            catalog_card
        ):
            raise HTTPException(
                status_code=400,
                detail=f'Max {MAX_COPIES_PER_CARD} copies of "{catalog_card.name}" per deck',
            )

        variant_quantity = _variant_quantity(card, "standard")
        allocated = _allocated_for(db, card.id, "standard")
        available = variant_quantity - allocated
        if quantity_in_deck > available:
            raise HTTPException(
                status_code=400,
                detail=f'Only {available} standard copies of "{catalog_card.name}" available',
            )

        deck_total += quantity_in_deck
        resolved.append((card, quantity_in_deck))

    return resolved, deck_total


def _get_owned_deck_or_404(db: Session, deck_id: int, user_id: int) -> models.Deck:
    deck = db.get(models.Deck, deck_id)
    if not deck or deck.user_id != user_id:
        raise HTTPException(status_code=404, detail="Deck not found")
    return deck


@router.get("", response_model=list[schemas.DeckOut])
def list_decks(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    decks = db.query(models.Deck).filter(models.Deck.user_id == current_user.id).all()
    return [_to_deck_out(db, d, current_user.language) for d in decks]


@router.get("/combat-options", response_model=list[schemas.DeckCombatOption])
def list_combat_options(db: Session = Depends(get_db)):
    """Every user's decks, read-only (name/type/owner only, no card contents)
    -- the one place decks are visible across users, for the Combat Log's
    deck pickers. Registered before /{deck_id} so this literal path isn't
    shadowed by the path parameter."""
    rows = (
        db.query(models.Deck, models.User)
        .join(models.User, models.Deck.user_id == models.User.id)
        .filter(models.Deck.deck_type != "phantom")
    )
    return [
        schemas.DeckCombatOption(
            id=deck.id,
            name=deck.name,
            deck_type=deck.deck_type,
            has_wdc_cards=deck.has_wdc_cards,
            owner_id=owner.id,
            owner_label=owner.pseudo or owner.email,
        )
        for deck, owner in rows
    ]


@router.delete("", response_model=schemas.DeckWipeResult)
def delete_all_decks(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Wipe the current user's own decks (and their deck_cards/deck_history via
    cascade). Any combat referencing one of those decks has its deck_a_id/
    deck_b_id set to NULL instead (ON DELETE SET NULL on combats.deck_a_id/
    deck_b_id) -- the combat row and its frozen snapshot survive, same as
    deleting a single deck -- this can affect a combat even if the *other*
    side's deck belongs to a different user. Other users' decks, and this
    user's collection, are untouched."""
    own_deck_ids = [
        d.id
        for d in db.query(models.Deck.id).filter(models.Deck.user_id == current_user.id)
    ]
    deck_count = len(own_deck_ids)

    if own_deck_ids:
        db.query(models.DeckCard).filter(
            models.DeckCard.deck_id.in_(own_deck_ids)
        ).delete(synchronize_session=False)
        db.query(models.Deck).filter(models.Deck.id.in_(own_deck_ids)).delete(
            synchronize_session=False
        )
    db.commit()

    logger.warning(
        "delete-all-decks: user_id=%s wiped %d deck(s)", current_user.id, deck_count
    )
    return schemas.DeckWipeResult(deleted_decks=deck_count)


@router.post("", response_model=schemas.DeckOut, status_code=201)
def create_deck(
    payload: schemas.DeckCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    if (
        db.query(models.Deck)
        .filter(
            models.Deck.user_id == current_user.id, models.Deck.name == payload.name
        )
        .first()
    ):
        raise HTTPException(
            status_code=400, detail="A deck with this name already exists"
        )

    catalog_totals = _parse_decklist_matched_entries(db, payload.decklist_text)
    resolved_cards: list[tuple[models.Card, int]] = []
    if catalog_totals and payload.deck_type != "phantom":
        resolved_cards, deck_total = _resolve_normal_paste_entries(
            db, current_user.id, catalog_totals
        )
        if deck_total > MAX_DECK_SIZE:
            raise HTTPException(
                status_code=400, detail=f"Deck cannot exceed {MAX_DECK_SIZE} cards"
            )

    deck = models.Deck(
        user_id=current_user.id,
        name=payload.name,
        description=payload.description,
        deck_type=payload.deck_type,
    )
    db.add(deck)
    db.flush()
    _log_deck_history(db, deck.id, "created", detail=deck.name)

    if payload.deck_type == "phantom":
        for catalog_id, quantity_in_deck in catalog_totals.items():
            catalog_card = db.get(models.CardCatalog, catalog_id)
            if catalog_card is None:
                continue
            db.add(
                models.DeckCard(
                    deck_id=deck.id,
                    catalog_id=catalog_id,
                    variant_type="standard",
                    quantity_in_deck=quantity_in_deck,
                )
            )
            _log_deck_history(
                db,
                deck.id,
                "card_added",
                detail=catalog_card.name,
                new_value=str(quantity_in_deck),
                variant_type="standard",
            )
    else:
        for card, quantity_in_deck in resolved_cards:
            db.add(
                models.DeckCard(
                    deck_id=deck.id,
                    card_id=card.id,
                    variant_type="standard",
                    quantity_in_deck=quantity_in_deck,
                )
            )
            _log_deck_history(
                db,
                deck.id,
                "card_added",
                detail=card.catalog_card.name,
                new_value=str(quantity_in_deck),
                variant_type="standard",
            )

    db.flush()
    _recompute_has_wdc_cards(db, deck.id)
    db.commit()
    db.refresh(deck)
    return _to_deck_out(db, deck, current_user.language)


def _resolve_drafts_for_import(
    db: Session,
    deck_name: str,
    deck_type: str,
    drafts_data,
    deck_cards_baseline: dict[int, int],
) -> list[tuple[str, list[tuple[models.CardCatalog, int]]]]:
    """Validates a deck export's `drafts` list ahead of writing anything, mirroring
    the checks applied when a draft entry is normally added/edited (see
    routers/deck_upgrade_drafts.py and data-model.md's `deck_upgrade_draft_cards`):
    each entry's card must resolve in the catalog, and its resulting quantity
    (this new deck's baseline + the delta) must stay within 0-4 (Basic Energy
    unlimited). `deck_cards_baseline` maps catalog_id -> quantity_in_deck for the
    cards the import is about to create for this deck."""
    if not drafts_data:
        return []
    if deck_type != "normal":
        raise HTTPException(
            status_code=400,
            detail=f'Deck "{deck_name}" is not a Normal deck and cannot have upgrade drafts',
        )

    resolved_drafts: list[tuple[str, list[tuple[models.CardCatalog, int]]]] = []
    seen_draft_names: set[str] = set()
    for draft_entry in drafts_data:
        draft_name = draft_entry.get("name")
        if not draft_name:
            raise HTTPException(
                status_code=400,
                detail=f'A draft in deck "{deck_name}" is missing a name',
            )
        if draft_name in seen_draft_names:
            raise HTTPException(
                status_code=400,
                detail=f'Duplicate draft name "{draft_name}" in deck "{deck_name}"',
            )
        seen_draft_names.add(draft_name)

        resolved_entries: list[tuple[models.CardCatalog, int]] = []
        for entry in draft_entry.get("entries", []):
            set_code = entry.get("set_code")
            card_number = entry.get("card_number")
            quantity_delta = entry.get("quantity_delta")
            if (
                not set_code
                or not card_number
                or not isinstance(quantity_delta, int)
                or quantity_delta == 0
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f'Invalid draft entry in draft "{draft_name}" (deck "{deck_name}")',
                )
            catalog_card = (
                db.query(models.CardCatalog)
                .filter(
                    models.CardCatalog.set_code == set_code,
                    models.CardCatalog.card_number == card_number,
                )
                .first()
            )
            if not catalog_card:
                raise HTTPException(
                    status_code=400,
                    detail=f'Unknown card "{entry.get("name", f"{set_code} {card_number}")}" in draft '
                    f'"{draft_name}" (deck "{deck_name}")',
                )
            baseline = deck_cards_baseline.get(catalog_card.id, 0)
            result = baseline + quantity_delta
            if result < 0 or (
                result > MAX_COPIES_PER_CARD and not _is_basic_energy(catalog_card)
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f'Draft "{draft_name}" entry for "{catalog_card.name}" results '
                    f'in an invalid quantity (deck "{deck_name}")',
                )
            resolved_entries.append((catalog_card, quantity_delta))
        resolved_drafts.append((draft_name, resolved_entries))
    return resolved_drafts


def _create_drafts_for_deck(
    db: Session,
    deck: models.Deck,
    resolved_drafts: list[tuple[str, list[tuple[models.CardCatalog, int]]]],
) -> None:
    """Drafts round-tripped through deck export/import always target the
    `standard` variant -- draft entries added interactively (via the drafts
    UI's search-add) are the only place a variant is picked, see
    routers/deck_upgrade_drafts.py."""
    for draft_name, resolved_entries in resolved_drafts:
        draft = models.DeckUpgradeDraft(deck_id=deck.id, name=draft_name)
        db.add(draft)
        db.flush()
        for catalog_card, quantity_delta in resolved_entries:
            db.add(
                models.DeckUpgradeDraftCard(
                    draft_id=draft.id,
                    catalog_id=catalog_card.id,
                    variant_type="standard",
                    quantity_delta=quantity_delta,
                )
            )


@router.post("/import", response_model=schemas.DeckOut, status_code=201)
def import_deck(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Import a deck export as a brand-new deck. Cards are matched to the catalog
    by set code and card number, then to the collection by catalog card. Rejects outright
    (no partial deck created) if the deck name already exists, a card isn't in
    the catalog, isn't owned, or the usual deck-building limits are violated."""
    if not file.filename or not file.filename.endswith(".json"):
        raise HTTPException(status_code=400, detail="Expected a .json file")

    try:
        data = json.load(file.file)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON file")

    name = data.get("name")
    if not name:
        raise HTTPException(status_code=400, detail="Deck export is missing a name")
    if (
        db.query(models.Deck)
        .filter(models.Deck.user_id == current_user.id, models.Deck.name == name)
        .first()
    ):
        raise HTTPException(
            status_code=400, detail=f'A deck named "{name}" already exists'
        )
    deck_type = data.get("deck_type") or "normal"
    if deck_type not in ("normal", "phantom"):
        deck_type = "normal"

    resolved: list[tuple[models.Card, str, int]] = []
    resolved_catalog: dict[tuple[int, str], tuple[models.CardCatalog, str, int]] = {}
    card_running_totals: dict[int, int] = {}
    deck_total = 0
    for entry in data.get("cards", []):
        set_code = entry.get("set_code")
        card_number = entry.get("card_number")
        quantity_in_deck = entry.get("quantity_in_deck")
        variant_type = entry.get("variant_type") or "standard"
        if (
            not set_code
            or not card_number
            or not isinstance(quantity_in_deck, int)
            or quantity_in_deck < 1
        ):
            raise HTTPException(
                status_code=400, detail="Invalid card entry in deck export"
            )

        catalog_card = (
            db.query(models.CardCatalog)
            .filter(
                models.CardCatalog.set_code == set_code,
                models.CardCatalog.card_number == card_number,
            )
            .first()
        )
        if not catalog_card:
            raise HTTPException(
                status_code=400,
                detail=f'Unknown card "{entry.get("name", f"{set_code} {card_number}")}" not in catalog',
            )

        if deck_type == "phantom":
            key = (catalog_card.id, variant_type)
            existing = resolved_catalog.get(key)
            new_qty = (existing[2] if existing else 0) + quantity_in_deck
            resolved_catalog[key] = (catalog_card, variant_type, new_qty)
            continue

        card = (
            db.query(models.Card)
            .filter(
                models.Card.user_id == current_user.id,
                models.Card.catalog_id == catalog_card.id,
            )
            .first()
        )
        if not card:
            raise HTTPException(
                status_code=400,
                detail=f'Card "{catalog_card.name}" is not in your collection',
            )

        card_total = card_running_totals.get(card.id, 0) + quantity_in_deck
        if card_total > MAX_COPIES_PER_CARD and not _is_basic_energy(catalog_card):
            raise HTTPException(
                status_code=400,
                detail=f"Max {MAX_COPIES_PER_CARD} copies of a card per deck",
            )
        card_running_totals[card.id] = card_total

        variant_quantity = _variant_quantity(card, variant_type)
        allocated = _allocated_for(db, card.id, variant_type)
        available = variant_quantity - allocated
        if quantity_in_deck > available:
            raise HTTPException(
                status_code=400,
                detail=f'Only {available} copies of "{catalog_card.name}" ({variant_type}) available',
            )

        deck_total += quantity_in_deck
        resolved.append((card, variant_type, quantity_in_deck))

    if deck_type != "phantom" and deck_total > MAX_DECK_SIZE:
        raise HTTPException(
            status_code=400, detail=f"Deck cannot exceed {MAX_DECK_SIZE} cards"
        )

    deck_cards_baseline: dict[int, int] = {}
    for card, _variant_type, qty in resolved:
        deck_cards_baseline[card.catalog_id] = (
            deck_cards_baseline.get(card.catalog_id, 0) + qty
        )
    resolved_drafts = _resolve_drafts_for_import(
        db, name, deck_type, data.get("drafts"), deck_cards_baseline
    )

    deck = models.Deck(
        user_id=current_user.id,
        name=name,
        description=data.get("description"),
        deck_type=deck_type,
    )
    db.add(deck)
    db.flush()
    _log_deck_history(db, deck.id, "created", detail=deck.name)
    if deck_type == "phantom":
        for catalog_card, variant_type, quantity_in_deck in resolved_catalog.values():
            db.add(
                models.DeckCard(
                    deck_id=deck.id,
                    catalog_id=catalog_card.id,
                    variant_type=variant_type,
                    quantity_in_deck=quantity_in_deck,
                )
            )
            _log_deck_history(
                db,
                deck.id,
                "card_added",
                detail=catalog_card.name,
                new_value=str(quantity_in_deck),
                variant_type=variant_type,
            )
    else:
        for card, variant_type, quantity_in_deck in resolved:
            db.add(
                models.DeckCard(
                    deck_id=deck.id,
                    card_id=card.id,
                    variant_type=variant_type,
                    quantity_in_deck=quantity_in_deck,
                )
            )
            _log_deck_history(
                db,
                deck.id,
                "card_added",
                detail=card.catalog_card.name,
                new_value=str(quantity_in_deck),
                variant_type=variant_type,
            )
    _create_drafts_for_deck(db, deck, resolved_drafts)
    db.flush()
    _recompute_has_wdc_cards(db, deck.id)
    db.commit()
    db.refresh(deck)
    return _to_deck_out(db, deck, current_user.language)


def _drafts_for_export(deck: models.Deck) -> list[schemas.DeckExportDraft]:
    return [
        schemas.DeckExportDraft(
            name=draft.name,
            entries=[
                schemas.DeckExportDraftEntry(
                    name=entry.catalog_card.name,
                    set_code=entry.catalog_card.set_code,
                    card_number=entry.catalog_card.card_number,
                    variant_type=entry.variant_type,
                    quantity_delta=entry.quantity_delta,
                )
                for entry in draft.entries
            ],
        )
        for draft in deck.upgrade_drafts
    ]


@router.get("/export", response_model=schemas.DeckExportAll)
def export_all_decks(
    response: Response,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    response.headers["Content-Disposition"] = "attachment; filename=decks.json"
    decks = (
        db.query(models.Deck)
        .filter(models.Deck.user_id == current_user.id)
        .order_by(models.Deck.name)
        .all()
    )
    return schemas.DeckExportAll(
        decks=[
            schemas.DeckExport(
                name=deck.name,
                description=deck.description,
                deck_type=deck.deck_type,
                cards=[
                    schemas.DeckExportCardItem(
                        name=_catalog_card_for(dc).name,
                        set_code=_catalog_card_for(dc).set_code,
                        card_number=_catalog_card_for(dc).card_number,
                        variant_type=dc.variant_type,
                        quantity_in_deck=dc.quantity_in_deck,
                    )
                    for dc in deck.deck_cards
                ],
                drafts=_drafts_for_export(deck),
            )
            for deck in decks
        ]
    )


@router.post("/import-all", response_model=list[schemas.DeckOut], status_code=201)
def import_all_decks(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Import a bundle of decks as produced by Export all decks. All-or-nothing for
    the whole batch: every deck is created (and its cards flushed, not committed)
    one at a time, reusing the exact same per-card checks as the single-deck import
    — flushing as we go means availability is checked against, and correctly shared
    with, decks already created earlier in this same batch. If any deck fails, the
    whole transaction is rolled back, so nothing from the batch is left behind."""
    if not file.filename or not file.filename.endswith(".json"):
        logger.warning(
            "import-all rejected: filename=%r is not a .json file", file.filename
        )
        raise HTTPException(status_code=400, detail="Expected a .json file")

    try:
        data = json.load(file.file)
    except json.JSONDecodeError as exc:
        logger.warning(
            "import-all rejected: invalid JSON in %r (%s)", file.filename, exc
        )
        raise HTTPException(status_code=400, detail="Invalid JSON file")

    deck_entries = data.get("decks")
    if not isinstance(deck_entries, list) or not deck_entries:
        logger.warning(
            "import-all rejected: %r has no 'decks' list (got %s)",
            file.filename,
            type(deck_entries).__name__,
        )
        raise HTTPException(status_code=400, detail="Export file has no decks")

    logger.info(
        "import-all: starting import of %d deck(s) from %r",
        len(deck_entries),
        file.filename,
    )

    seen_names: set[str] = set()
    for deck_entry in deck_entries:
        name = deck_entry.get("name")
        if not name:
            logger.warning(
                "import-all rejected: deck entry missing a name: %r", deck_entry
            )
            raise HTTPException(
                status_code=400, detail="A deck in the export is missing a name"
            )
        if name in seen_names:
            logger.warning(
                "import-all rejected: duplicate deck name %r in export file", name
            )
            raise HTTPException(
                status_code=400, detail=f'Duplicate deck name "{name}" in export file'
            )
        seen_names.add(name)
        if (
            db.query(models.Deck)
            .filter(models.Deck.user_id == current_user.id, models.Deck.name == name)
            .first()
        ):
            logger.warning("import-all rejected: deck %r already exists", name)
            raise HTTPException(
                status_code=400, detail=f'A deck named "{name}" already exists'
            )

    created: list[models.Deck] = []
    try:
        for deck_entry in deck_entries:
            name = deck_entry["name"]
            deck_type = deck_entry.get("deck_type") or "normal"
            if deck_type not in ("normal", "phantom"):
                deck_type = "normal"

            resolved: list[tuple[models.Card, str, int]] = []
            resolved_catalog: dict[
                tuple[int, str], tuple[models.CardCatalog, str, int]
            ] = {}
            card_running_totals: dict[int, int] = {}
            deck_total = 0
            for entry in deck_entry.get("cards", []):
                set_code = entry.get("set_code")
                card_number = entry.get("card_number")
                quantity_in_deck = entry.get("quantity_in_deck")
                variant_type = entry.get("variant_type") or "standard"
                if (
                    not set_code
                    or not card_number
                    or not isinstance(quantity_in_deck, int)
                    or quantity_in_deck < 1
                ):
                    logger.warning(
                        "import-all rejected: invalid card entry %r in deck %r",
                        entry,
                        name,
                    )
                    raise HTTPException(
                        status_code=400, detail=f'Invalid card entry in deck "{name}"'
                    )

                catalog_card = (
                    db.query(models.CardCatalog)
                    .filter(
                        models.CardCatalog.set_code == set_code,
                        models.CardCatalog.card_number == card_number,
                    )
                    .first()
                )
                if not catalog_card:
                    logger.warning(
                        "import-all rejected: set_code/card_number (%r, %r) not found in catalog (deck %r, entry=%r)",
                        set_code,
                        card_number,
                        name,
                        entry,
                    )
                    raise HTTPException(
                        status_code=400,
                        detail=f'Unknown card "{entry.get("name", f"{set_code} {card_number}")}" not in catalog (deck "{name}")',
                    )

                if deck_type == "phantom":
                    key = (catalog_card.id, variant_type)
                    existing_entry = resolved_catalog.get(key)
                    new_qty = (
                        existing_entry[2] if existing_entry else 0
                    ) + quantity_in_deck
                    resolved_catalog[key] = (catalog_card, variant_type, new_qty)
                    continue

                card = (
                    db.query(models.Card)
                    .filter(
                        models.Card.user_id == current_user.id,
                        models.Card.catalog_id == catalog_card.id,
                    )
                    .first()
                )
                if not card:
                    logger.warning(
                        "import-all rejected: catalog card %r (id=%s) not owned by user (deck %r)",
                        catalog_card.name,
                        catalog_card.id,
                        name,
                    )
                    raise HTTPException(
                        status_code=400,
                        detail=f'Card "{catalog_card.name}" is not in your collection (deck "{name}")',
                    )

                card_total = card_running_totals.get(card.id, 0) + quantity_in_deck
                if card_total > MAX_COPIES_PER_CARD and not _is_basic_energy(
                    catalog_card
                ):
                    logger.warning(
                        "import-all rejected: %r requests %d copies of %r (max %d, deck %r)",
                        name,
                        card_total,
                        catalog_card.name,
                        MAX_COPIES_PER_CARD,
                        name,
                    )
                    raise HTTPException(
                        status_code=400,
                        detail=f'Max {MAX_COPIES_PER_CARD} copies of "{catalog_card.name}" per deck (deck "{name}")',
                    )
                card_running_totals[card.id] = card_total

                variant_quantity = _variant_quantity(card, variant_type)
                allocated = _allocated_for(db, card.id, variant_type)
                available = variant_quantity - allocated
                if quantity_in_deck > available:
                    logger.warning(
                        "import-all rejected: deck %r wants %d copies of %r (%s) but only %d available "
                        "(owned=%d, already allocated=%d)",
                        name,
                        quantity_in_deck,
                        catalog_card.name,
                        variant_type,
                        available,
                        variant_quantity,
                        allocated,
                    )
                    raise HTTPException(
                        status_code=400,
                        detail=f'Only {available} copies of "{catalog_card.name}" ({variant_type}) available (deck "{name}")',
                    )

                deck_total += quantity_in_deck
                resolved.append((card, variant_type, quantity_in_deck))

            if deck_type != "phantom" and deck_total > MAX_DECK_SIZE:
                logger.warning(
                    "import-all rejected: deck %r has %d cards (max %d)",
                    name,
                    deck_total,
                    MAX_DECK_SIZE,
                )
                raise HTTPException(
                    status_code=400,
                    detail=f'Deck "{name}" cannot exceed {MAX_DECK_SIZE} cards',
                )

            deck_cards_baseline: dict[int, int] = {}
            for card, _variant_type, qty in resolved:
                deck_cards_baseline[card.catalog_id] = (
                    deck_cards_baseline.get(card.catalog_id, 0) + qty
                )
            resolved_drafts = _resolve_drafts_for_import(
                db, name, deck_type, deck_entry.get("drafts"), deck_cards_baseline
            )

            deck = models.Deck(
                user_id=current_user.id,
                name=name,
                description=deck_entry.get("description"),
                deck_type=deck_type,
            )
            db.add(deck)
            db.flush()
            _log_deck_history(db, deck.id, "created", detail=deck.name)
            if deck_type == "phantom":
                for (
                    catalog_card,
                    variant_type,
                    quantity_in_deck,
                ) in resolved_catalog.values():
                    db.add(
                        models.DeckCard(
                            deck_id=deck.id,
                            catalog_id=catalog_card.id,
                            variant_type=variant_type,
                            quantity_in_deck=quantity_in_deck,
                        )
                    )
                    _log_deck_history(
                        db,
                        deck.id,
                        "card_added",
                        detail=catalog_card.name,
                        new_value=str(quantity_in_deck),
                        variant_type=variant_type,
                    )
            else:
                for card, variant_type, quantity_in_deck in resolved:
                    db.add(
                        models.DeckCard(
                            deck_id=deck.id,
                            card_id=card.id,
                            variant_type=variant_type,
                            quantity_in_deck=quantity_in_deck,
                        )
                    )
                    _log_deck_history(
                        db,
                        deck.id,
                        "card_added",
                        detail=card.catalog_card.name,
                        new_value=str(quantity_in_deck),
                        variant_type=variant_type,
                    )
            _create_drafts_for_deck(db, deck, resolved_drafts)
            db.flush()
            _recompute_has_wdc_cards(db, deck.id)
            created.append(deck)
    except HTTPException:
        logger.warning(
            "import-all rolled back: none of the %d deck(s) from %r were created",
            len(deck_entries),
            file.filename,
        )
        db.rollback()
        raise

    db.commit()
    for deck in created:
        db.refresh(deck)
    logger.info(
        "import-all: successfully imported %d deck(s) from %r",
        len(created),
        file.filename,
    )
    return [_to_deck_out(db, deck, current_user.language) for deck in created]


@router.get("/{deck_id}", response_model=schemas.DeckDetailOut)
def get_deck(
    deck_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)
    return _to_deck_detail_out(db, deck, current_user.language)


def _deck_cards_for_export(
    db: Session, deck: models.Deck, mode: str, user_id: int
) -> list[tuple[models.DeckCard, int]]:
    """`mode` only filters a phantom deck's want-list -- every card in a
    normal deck is already fully owned by definition (it can't be added
    otherwise), so a non-"full" mode would always filter to nothing there and
    is simply ignored. Returns each kept deck_card paired with the quantity
    to actually export -- for "full" that's just quantity_in_deck, but
    "missing"/"not_available" export only the remaining shortfall rather
    than the full wanted amount, since some copies are already covered:
    - "missing": keeps only cards not yet fully owned (owned < wanted),
      exporting (wanted - owned) -- e.g. wanted 4, owned 1 exports 3
    - "not_available": keeps only cards whose free/unallocated copies don't
      already cover what's wanted (available < wanted), exporting
      (wanted - available) -- stricter than "missing", since some owned
      copies may already be locked into another deck
    """
    if deck.deck_type != "phantom" or mode == "full":
        return [(dc, dc.quantity_in_deck) for dc in deck.deck_cards]

    kept = []
    for dc in deck.deck_cards:
        owned, available = _owned_and_available_for(
            db, _owned_card_for(db, user_id, dc.catalog_id), dc.variant_type
        )
        if mode == "missing":
            if owned >= dc.quantity_in_deck:
                continue
            kept.append((dc, dc.quantity_in_deck - owned))
        else:
            if available >= dc.quantity_in_deck:
                continue
            kept.append((dc, dc.quantity_in_deck - available))
    return kept


@router.get("/{deck_id}/export", response_model=schemas.DeckExport)
def export_deck(
    deck_id: int,
    response: Response,
    mode: str = Query("full", pattern="^(full|missing|not_available)$"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)
    response.headers["Content-Disposition"] = f"attachment; filename={deck.name}.json"
    deck_cards = _deck_cards_for_export(db, deck, mode, current_user.id)

    return schemas.DeckExport(
        name=deck.name,
        description=deck.description,
        deck_type=deck.deck_type,
        cards=[
            schemas.DeckExportCardItem(
                name=_catalog_card_for(dc).name,
                set_code=_catalog_card_for(dc).set_code,
                card_number=_catalog_card_for(dc).card_number,
                variant_type=dc.variant_type,
                quantity_in_deck=quantity,
            )
            for dc, quantity in deck_cards
        ],
        drafts=_drafts_for_export(deck),
    )


@router.get("/{deck_id}/export/text", response_class=Response)
def export_deck_text(
    deck_id: int,
    format: str = Query(..., pattern="^(tcgplayer|cardmarket)$"),
    mode: str = Query("full", pattern="^(full|missing|not_available)$"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Renders the deck as a copyable TCGplayer/PTCGL or Cardmarket decklist
    -- the exact same format/matching logic as the Decklist Converter (see
    decklist_convert.py and documentation/features.md's "Decklist
    Converter"), so a card's Cardmarket line always carries its
    ability/attack disambiguator bracket the same way a converted paste
    would."""
    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)
    deck_cards = _deck_cards_for_export(db, deck, mode, current_user.id)

    entries = [
        decklist_convert.ConvertedEntry(
            quantity=quantity,
            raw_line="",
            matched=True,
            name=_catalog_card_for(dc).name,
            set_name=decklist_convert.clean_set_name(_catalog_card_for(dc).set_name),
            set_code=_catalog_card_for(dc).set_code,
            card_number=_catalog_card_for(dc).card_number,
            image_path=_catalog_card_for(dc).image_path,
            catalog_id=_catalog_card_for(dc).id,
            supertype=_catalog_card_for(dc).supertype,
            **decklist_convert.cardmarket_move_names(_catalog_card_for(dc)),
        )
        for dc, quantity in deck_cards
    ]
    text = (
        decklist_convert.render_tcgplayer(entries)
        if format == "tcgplayer"
        else decklist_convert.render_cardmarket(entries)
    )
    return Response(content=text, media_type="text/plain")


@router.post("/{deck_id}/copy", response_model=schemas.DeckOut, status_code=201)
def copy_deck(
    deck_id: int,
    payload: schemas.DeckCopyRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Duplicate a deck under a new name, including its cards. All-or-nothing:
    if any card doesn't have enough available copies to duplicate (availability
    is shared across decks), the whole copy is rejected before anything is written."""
    source = _get_owned_deck_or_404(db, deck_id, current_user.id)

    if not payload.name or not payload.name.strip():
        raise HTTPException(status_code=400, detail="A deck name is required")
    if (
        db.query(models.Deck)
        .filter(
            models.Deck.user_id == current_user.id, models.Deck.name == payload.name
        )
        .first()
    ):
        raise HTTPException(
            status_code=400, detail="A deck with this name already exists"
        )

    if source.deck_type != "phantom":
        for dc in source.deck_cards:
            variant_quantity = _variant_quantity(dc.card, dc.variant_type)
            allocated = _allocated_for(db, dc.card_id, dc.variant_type)
            available = variant_quantity - allocated
            if dc.quantity_in_deck > available:
                raise HTTPException(
                    status_code=400,
                    detail=f'Only {available} copies of "{dc.card.catalog_card.name}" ({dc.variant_type}) available',
                )

    new_deck = models.Deck(
        user_id=current_user.id,
        name=payload.name,
        description=source.description,
        deck_type=source.deck_type,
    )
    db.add(new_deck)
    db.flush()
    _log_deck_history(db, new_deck.id, "copied", detail=f'Copied from "{source.name}"')
    for dc in source.deck_cards:
        if source.deck_type == "phantom":
            db.add(
                models.DeckCard(
                    deck_id=new_deck.id,
                    catalog_id=dc.catalog_id,
                    variant_type=dc.variant_type,
                    quantity_in_deck=dc.quantity_in_deck,
                )
            )
            _log_deck_history(
                db,
                new_deck.id,
                "card_added",
                detail=dc.catalog_card.name,
                new_value=str(dc.quantity_in_deck),
                variant_type=dc.variant_type,
            )
        else:
            db.add(
                models.DeckCard(
                    deck_id=new_deck.id,
                    card_id=dc.card_id,
                    variant_type=dc.variant_type,
                    quantity_in_deck=dc.quantity_in_deck,
                )
            )
            _log_deck_history(
                db,
                new_deck.id,
                "card_added",
                detail=dc.card.catalog_card.name,
                new_value=str(dc.quantity_in_deck),
                variant_type=dc.variant_type,
            )
    db.flush()
    _recompute_has_wdc_cards(db, new_deck.id)
    db.commit()
    db.refresh(new_deck)
    return _to_deck_out(db, new_deck, current_user.language)


@router.get("/{deck_id}/history", response_model=schemas.DeckHistoryPage)
def get_deck_history(
    deck_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    _get_owned_deck_or_404(db, deck_id, current_user.id)
    query = (
        db.query(models.DeckHistory)
        .filter(models.DeckHistory.deck_id == deck_id)
        .order_by(models.DeckHistory.created_at.desc(), models.DeckHistory.id.desc())
    )
    total = query.count()
    entries = query.offset((page - 1) * page_size).limit(page_size).all()
    return schemas.DeckHistoryPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[schemas.DeckHistoryOut.model_validate(h) for h in entries],
    )


@router.put("/{deck_id}", response_model=schemas.DeckOut)
def update_deck(
    deck_id: int,
    payload: schemas.DeckUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)

    if payload.name is not None and payload.name != deck.name:
        if (
            db.query(models.Deck)
            .filter(
                models.Deck.user_id == current_user.id,
                models.Deck.name == payload.name,
            )
            .first()
        ):
            raise HTTPException(
                status_code=400, detail="A deck with this name already exists"
            )
        _log_deck_history(
            db, deck.id, "renamed", old_value=deck.name, new_value=payload.name
        )
        deck.name = payload.name

    if payload.description is not None and payload.description != deck.description:
        _log_deck_history(
            db,
            deck.id,
            "description_changed",
            old_value=deck.description,
            new_value=payload.description,
        )
        deck.description = payload.description

    if payload.poster_card_ids is not None:
        if len(payload.poster_card_ids) > 3:
            raise HTTPException(status_code=400, detail="At most 3 poster cards")
        if len(set(payload.poster_card_ids)) != len(payload.poster_card_ids):
            raise HTTPException(status_code=400, detail="Poster cards must be distinct")
        deck_cards_by_id = {
            dc.id: dc
            for dc in db.query(models.DeckCard).filter(
                models.DeckCard.deck_id == deck.id
            )
        }
        for deck_card_id in payload.poster_card_ids:
            if deck_card_id not in deck_cards_by_id:
                raise HTTPException(
                    status_code=400, detail="Poster card is not in this deck"
                )
        for deck_card in deck_cards_by_id.values():
            deck_card.poster_slot = None
        for slot, deck_card_id in enumerate(payload.poster_card_ids):
            deck_cards_by_id[deck_card_id].poster_slot = slot

    db.commit()
    db.refresh(deck)
    return _to_deck_out(db, deck, current_user.language)


@router.delete("/{deck_id}", status_code=204)
def delete_deck(
    deck_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)
    db.delete(deck)
    db.commit()


@router.post("/{deck_id}/cards", response_model=schemas.DeckCardOut, status_code=201)
def add_card_to_deck(
    deck_id: int,
    payload: schemas.DeckCardCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):

    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)

    variant_type = payload.variant_type or "standard"

    if deck.deck_type == "phantom":
        if payload.catalog_id is None or payload.card_id is not None:
            raise HTTPException(
                status_code=400,
                detail="A phantom deck's cards are keyed by catalog_id, not card_id",
            )

        catalog_card = db.get(models.CardCatalog, payload.catalog_id)
        if not catalog_card:
            raise HTTPException(status_code=404, detail="Card not found in catalog")

        existing = (
            db.query(models.DeckCard)
            .filter(
                models.DeckCard.deck_id == deck_id,
                models.DeckCard.catalog_id == payload.catalog_id,
                models.DeckCard.variant_type == variant_type,
            )
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=400,
                detail="Card already in this deck; use update to change its quantity",
            )

        deck_card = models.DeckCard(
            deck_id=deck_id,
            catalog_id=payload.catalog_id,
            variant_type=variant_type,
            quantity_in_deck=payload.quantity_in_deck,
        )
        db.add(deck_card)
        _log_deck_history(
            db,
            deck_id,
            "card_added",
            detail=catalog_card.name,
            new_value=str(payload.quantity_in_deck),
            variant_type=variant_type,
        )
        db.flush()
        _recompute_has_wdc_cards(db, deck_id)
        db.commit()
        db.refresh(deck_card)
        return _to_deck_card_out(db, deck_card, current_user.language)

    if payload.card_id is None or payload.catalog_id is not None:
        raise HTTPException(
            status_code=400,
            detail="A normal deck's cards are keyed by card_id, not catalog_id",
        )

    card = db.get(models.Card, payload.card_id)
    if not card or card.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Card not found in collection")

    card_variants.check_variant_type(db, card.catalog_id, variant_type)

    existing = (
        db.query(models.DeckCard)
        .filter(
            models.DeckCard.deck_id == deck_id,
            models.DeckCard.card_id == payload.card_id,
            models.DeckCard.variant_type == variant_type,
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=400,
            detail="Card already in this deck; use update to change its quantity",
        )

    card_total = _card_total_in_deck(db, deck_id, payload.card_id)
    if (
        card_total + payload.quantity_in_deck > MAX_COPIES_PER_CARD
        and not _is_basic_energy(card.catalog_card)
    ):
        raise HTTPException(
            status_code=400,
            detail=f"Max {MAX_COPIES_PER_CARD} copies of a card per deck",
        )

    deck_total = _deck_total(db, deck_id)
    if deck_total + payload.quantity_in_deck > MAX_DECK_SIZE:
        raise HTTPException(
            status_code=400, detail=f"Deck cannot exceed {MAX_DECK_SIZE} cards"
        )

    variant_quantity = _variant_quantity(card, variant_type)
    allocated = _allocated_for(db, payload.card_id, variant_type)
    available = variant_quantity - allocated
    if payload.quantity_in_deck > available:
        raise HTTPException(
            status_code=400, detail=f"Only {available} copies available"
        )

    deck_card = models.DeckCard(
        deck_id=deck_id,
        card_id=payload.card_id,
        variant_type=variant_type,
        quantity_in_deck=payload.quantity_in_deck,
    )
    db.add(deck_card)
    _log_deck_history(
        db,
        deck_id,
        "card_added",
        detail=card.catalog_card.name,
        new_value=str(payload.quantity_in_deck),
        variant_type=variant_type,
    )
    db.flush()
    _recompute_has_wdc_cards(db, deck_id)
    db.commit()
    db.refresh(deck_card)
    return _to_deck_card_out(db, deck_card, current_user.language)


@router.post(
    "/{deck_id}/cards/bulk", response_model=schemas.DeckDetailOut, status_code=201
)
def bulk_add_cards_to_deck(
    deck_id: int,
    payload: schemas.DeckBulkAddRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Add several cards to a deck at once (e.g. from the Collection page's staging list).
    Unlike the single-card add, a card already in the deck has its quantity incremented
    instead of erroring. All-or-nothing: validates every item before writing anything,
    so a limit violation on one card never leaves a partial batch applied."""
    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)
    if deck.deck_type == "phantom":
        raise HTTPException(
            status_code=400,
            detail='Phantom decks use "Paste a decklist" to add cards, not bulk add',
        )

    merged: dict[tuple[int, str], int] = {}
    for item in payload.items:
        card = db.get(models.Card, item.card_id)
        if not card or card.user_id != current_user.id:
            raise HTTPException(status_code=404, detail="Card not found in collection")
        if item.all_variants:
            variant_types = sorted(
                card_variants.valid_variant_types(db, card.catalog_id)
            )
        else:
            variant_types = [item.variant_type or "standard"]
        for vt in variant_types:
            key = (item.card_id, vt)
            merged[key] = merged.get(key, 0) + item.quantity_in_deck

    return _bulk_add_cards(db, deck, merged, current_user.id, current_user.language)


def _bulk_add_cards(
    db: Session,
    deck: models.Deck,
    merged: dict[tuple[int, str], int],
    user_id: int,
    language: str | None = None,
) -> schemas.DeckDetailOut:
    """Shared normal-deck merge-add logic: a (card_id, variant_type) already in
    the deck has its quantity incremented, all-or-nothing against the usual
    deck-building limits (the 4-copy cap sums across every variant a card
    holds in this deck, not per-variant). Used by both the bulk-add endpoint
    (Collection staging list) and the normal-deck branch of "add cards from a
    pasted decklist" (which always merges under `variant_type="standard"`)."""
    deck_id = deck.id
    deck_total = _deck_total(db, deck_id)
    card_running_totals: dict[int, int] = {}
    resolved: list[tuple[models.DeckCard | None, models.Card, str, int]] = []
    for (card_id, variant_type), added_quantity in merged.items():
        card = db.get(models.Card, card_id)
        if not card or card.user_id != user_id:
            raise HTTPException(status_code=404, detail="Card not found in collection")

        existing = (
            db.query(models.DeckCard)
            .filter(
                models.DeckCard.deck_id == deck_id,
                models.DeckCard.card_id == card_id,
                models.DeckCard.variant_type == variant_type,
            )
            .first()
        )
        existing_quantity = existing.quantity_in_deck if existing else 0

        new_quantity = existing_quantity + added_quantity

        card_running_totals.setdefault(
            card_id, _card_total_in_deck(db, deck_id, card_id)
        )
        card_new_total = card_running_totals[card_id] + added_quantity
        if card_new_total > MAX_COPIES_PER_CARD and not _is_basic_energy(
            card.catalog_card
        ):
            raise HTTPException(
                status_code=400,
                detail=f'Max {MAX_COPIES_PER_CARD} copies of "{card.catalog_card.name}" per deck',
            )
        card_running_totals[card_id] = card_new_total

        variant_quantity = _variant_quantity(card, variant_type)
        allocated = _allocated_for(db, card_id, variant_type)
        available = variant_quantity - allocated + existing_quantity
        if added_quantity > available:
            raise HTTPException(
                status_code=400,
                detail=f'Only {available} copies of "{card.catalog_card.name}" ({variant_type}) available',
            )

        deck_total += added_quantity
        resolved.append((existing, card, variant_type, new_quantity))

    if deck_total > MAX_DECK_SIZE:
        raise HTTPException(
            status_code=400, detail=f"Deck cannot exceed {MAX_DECK_SIZE} cards"
        )

    for existing, card, variant_type, new_quantity in resolved:
        if existing:
            _log_deck_history(
                db,
                deck_id,
                "card_quantity_changed",
                detail=card.catalog_card.name,
                old_value=str(existing.quantity_in_deck),
                new_value=str(new_quantity),
                variant_type=variant_type,
            )
            existing.quantity_in_deck = new_quantity
        else:
            db.add(
                models.DeckCard(
                    deck_id=deck_id,
                    card_id=card.id,
                    variant_type=variant_type,
                    quantity_in_deck=new_quantity,
                )
            )
            _log_deck_history(
                db,
                deck_id,
                "card_added",
                detail=card.catalog_card.name,
                new_value=str(new_quantity),
                variant_type=variant_type,
            )

    db.flush()
    _recompute_has_wdc_cards(db, deck_id)
    db.commit()
    db.refresh(deck)
    return _to_deck_detail_out(db, deck, language)


@router.put("/{deck_id}/cards/{card_id}", response_model=schemas.DeckCardOut)
def update_card_in_deck(
    deck_id: int,
    card_id: int,
    payload: schemas.DeckCardUpdate,
    variant_type: str = Query("standard"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """For a phantom deck, `card_id` is used as the deck row's catalog_id
    instead -- see "phantom decks" in features.md. No cap/availability
    checks apply in that case. `variant_type` disambiguates which of a
    card's several deck rows (one per print variant) is being edited."""
    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)

    if deck.deck_type == "phantom":
        deck_card = (
            db.query(models.DeckCard)
            .filter(
                models.DeckCard.deck_id == deck_id,
                models.DeckCard.catalog_id == card_id,
                models.DeckCard.variant_type == variant_type,
            )
            .first()
        )
        if not deck_card:
            raise HTTPException(status_code=404, detail="Card not found in this deck")

        if payload.quantity_in_deck != deck_card.quantity_in_deck:
            _log_deck_history(
                db,
                deck_id,
                "card_quantity_changed",
                detail=deck_card.catalog_card.name,
                old_value=str(deck_card.quantity_in_deck),
                new_value=str(payload.quantity_in_deck),
                variant_type=variant_type,
            )
        deck_card.quantity_in_deck = payload.quantity_in_deck
        db.commit()
        db.refresh(deck_card)
        return _to_deck_card_out(db, deck_card, current_user.language)

    deck_card = (
        db.query(models.DeckCard)
        .filter(
            models.DeckCard.deck_id == deck_id,
            models.DeckCard.card_id == card_id,
            models.DeckCard.variant_type == variant_type,
        )
        .first()
    )
    if not deck_card:
        raise HTTPException(status_code=404, detail="Card not found in this deck")

    card_total = _card_total_in_deck(db, deck_id, card_id)
    card_new_total = card_total - deck_card.quantity_in_deck + payload.quantity_in_deck
    if card_new_total > MAX_COPIES_PER_CARD and not _is_basic_energy(
        deck_card.card.catalog_card
    ):
        raise HTTPException(
            status_code=400,
            detail=f"Max {MAX_COPIES_PER_CARD} copies of a card per deck",
        )

    deck_total = _deck_total(db, deck_id)
    new_total = deck_total - deck_card.quantity_in_deck + payload.quantity_in_deck
    if new_total > MAX_DECK_SIZE:
        raise HTTPException(
            status_code=400, detail=f"Deck cannot exceed {MAX_DECK_SIZE} cards"
        )

    card = deck_card.card
    variant_quantity = _variant_quantity(card, variant_type)
    allocated = _allocated_for(db, card_id, variant_type)
    available = variant_quantity - allocated + deck_card.quantity_in_deck
    if payload.quantity_in_deck > available:
        raise HTTPException(
            status_code=400, detail=f"Only {available} copies available"
        )

    if payload.quantity_in_deck != deck_card.quantity_in_deck:
        _log_deck_history(
            db,
            deck_id,
            "card_quantity_changed",
            detail=card.catalog_card.name,
            old_value=str(deck_card.quantity_in_deck),
            new_value=str(payload.quantity_in_deck),
            variant_type=variant_type,
        )

    deck_card.quantity_in_deck = payload.quantity_in_deck
    db.commit()
    db.refresh(deck_card)
    return _to_deck_card_out(db, deck_card, current_user.language)


@router.delete("/{deck_id}/cards/{card_id}", status_code=204)
def remove_card_from_deck(
    deck_id: int,
    card_id: int,
    variant_type: str = Query("standard"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)

    if deck.deck_type == "phantom":
        deck_card = (
            db.query(models.DeckCard)
            .filter(
                models.DeckCard.deck_id == deck_id,
                models.DeckCard.catalog_id == card_id,
                models.DeckCard.variant_type == variant_type,
            )
            .first()
        )
    else:
        deck_card = (
            db.query(models.DeckCard)
            .filter(
                models.DeckCard.deck_id == deck_id,
                models.DeckCard.card_id == card_id,
                models.DeckCard.variant_type == variant_type,
            )
            .first()
        )
    if not deck_card:
        raise HTTPException(status_code=404, detail="Card not found in this deck")

    _log_deck_history(
        db,
        deck_id,
        "card_removed",
        detail=_catalog_card_for(deck_card).name,
        old_value=str(deck_card.quantity_in_deck),
        variant_type=variant_type,
    )
    db.delete(deck_card)
    db.flush()
    _recompute_has_wdc_cards(db, deck_id)
    db.commit()


@router.post(
    "/{deck_id}/cards/from-paste",
    response_model=schemas.DeckDetailOut,
    status_code=201,
)
def add_cards_to_deck_from_paste(
    deck_id: int,
    payload: schemas.DeckPasteAddRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Parses a pasted decklist the same way deck creation does and merges its
    matched entries into the deck's existing cards -- a line matching a card
    already in the deck adds to its quantity_in_deck rather than inserting a
    duplicate row. For a phantom deck this is unchecked (catalog_id-keyed, no
    cap/availability checks, since phantom decks aren't allocation-tracked);
    for a normal deck it's resolved against the user's owned cards and
    validated exactly like the Collection staging list's bulk-add (must be
    owned, MAX_COPIES_PER_CARD, available quantity, MAX_DECK_SIZE),
    all-or-nothing."""
    deck = _get_owned_deck_or_404(db, deck_id, current_user.id)
    catalog_totals = _parse_decklist_matched_entries(db, payload.decklist_text)
    if not catalog_totals:
        raise HTTPException(
            status_code=400, detail="No cards could be matched in the pasted text"
        )

    if deck.deck_type != "phantom":
        card_quantities: dict[tuple[int, str], int] = {}
        for catalog_id, quantity_in_deck in catalog_totals.items():
            card = (
                db.query(models.Card)
                .filter(
                    models.Card.user_id == current_user.id,
                    models.Card.catalog_id == catalog_id,
                )
                .first()
            )
            if not card:
                catalog_card = db.get(models.CardCatalog, catalog_id)
                name = catalog_card.name if catalog_card else catalog_id
                raise HTTPException(
                    status_code=400,
                    detail=f'Card "{name}" is not in your collection',
                )
            card_quantities[(card.id, "standard")] = quantity_in_deck
        return _bulk_add_cards(
            db, deck, card_quantities, current_user.id, current_user.language
        )

    for catalog_id, quantity_in_deck in catalog_totals.items():
        catalog_card = db.get(models.CardCatalog, catalog_id)
        if catalog_card is None:
            continue

        existing = (
            db.query(models.DeckCard)
            .filter(
                models.DeckCard.deck_id == deck_id,
                models.DeckCard.catalog_id == catalog_id,
                models.DeckCard.variant_type == "standard",
            )
            .first()
        )
        if existing:
            new_qty = existing.quantity_in_deck + quantity_in_deck
            _log_deck_history(
                db,
                deck_id,
                "card_quantity_changed",
                detail=catalog_card.name,
                old_value=str(existing.quantity_in_deck),
                new_value=str(new_qty),
                variant_type="standard",
            )
            existing.quantity_in_deck = new_qty
        else:
            db.add(
                models.DeckCard(
                    deck_id=deck_id,
                    catalog_id=catalog_id,
                    variant_type="standard",
                    quantity_in_deck=quantity_in_deck,
                )
            )
            _log_deck_history(
                db,
                deck_id,
                "card_added",
                detail=catalog_card.name,
                new_value=str(quantity_in_deck),
                variant_type="standard",
            )

    db.flush()
    _recompute_has_wdc_cards(db, deck_id)
    db.commit()
    db.refresh(deck)
    return _to_deck_detail_out(db, deck, current_user.language)
