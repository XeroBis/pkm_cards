import json
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session, joinedload

from core.auth import get_current_user, require_auth
from core.database import get_db
from domains.decks import conversion as decklist_convert
from domains.decks.router import (
    MAX_COPIES_PER_CARD,
    MAX_DECK_SIZE,
    _allocated_for,
    _card_total_in_deck,
    _deck_total,
    _get_owned_deck_or_404,
    _is_basic_energy,
    _log_deck_history,
    _owned_and_available_for,
    _owned_card_for,
    _parse_decklist_matched_entries,
    _recompute_has_wdc_cards,
    _to_deck_detail_out,
    _variant_quantity,
)
from domains.shared import card_variants, models, schemas
from domains.shared.image_lang import (
    resolve_display_name,
    resolve_image_path,
    resolve_set_name,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/decks/{deck_id}/drafts",
    tags=["deck-upgrade-drafts"],
    dependencies=[Depends(require_auth)],
)


def _now() -> datetime:
    return datetime.now(UTC)


def _get_owned_normal_deck_or_404(
    db: Session, deck_id: int, user_id: int
) -> models.Deck:
    """Upgrade drafts are Normal-deck only -- see data-model.md's
    "Deck upgrade drafts are Normal-only"."""
    deck = _get_owned_deck_or_404(db, deck_id, user_id)
    if deck.deck_type != "normal":
        raise HTTPException(
            status_code=400,
            detail="Upgrade drafts are only available for Normal decks",
        )
    return deck


def _get_owned_draft_or_404(
    db: Session, deck: models.Deck, draft_id: int
) -> models.DeckUpgradeDraft:
    draft = db.get(models.DeckUpgradeDraft, draft_id)
    if not draft or draft.deck_id != deck.id:
        raise HTTPException(status_code=404, detail="Draft not found")
    return draft


def _current_quantities(deck: models.Deck) -> dict[tuple[int, str], int]:
    """(catalog_id, variant_type) -> quantity_in_deck, from the deck's
    current (real) deck_cards rows -- the baseline every draft entry's delta
    is measured against."""
    return {
        (dc.card.catalog_id, dc.variant_type): dc.quantity_in_deck
        for dc in deck.deck_cards
    }


def _current_standard_quantities(deck: models.Deck) -> dict[int, int]:
    """catalog_id -> quantity_in_deck, `standard`-variant only -- the
    baseline decklist-paste/JSON diffing uses, since pasted decklists carry
    no variant info (see documentation/features.md's "Deck Management"
    carve-out)."""
    return {
        catalog_id: qty
        for (catalog_id, variant_type), qty in _current_quantities(deck).items()
        if variant_type == "standard"
    }


def _parse_target_totals(db: Session, text: str) -> dict[int, int]:
    """catalog_id -> quantity, from either a pasted TCGplayer/PTCGL or
    Cardmarket decklist (reusing _parse_decklist_matched_entries), or --
    when that format isn't detected -- a deck-export JSON file's `cards`
    list (matched by set_code and card_number, same as import_deck). Returns {} if
    neither can be parsed."""
    text = (text or "").strip()
    if not text:
        return {}

    totals = _parse_decklist_matched_entries(db, text)
    if totals:
        return totals

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}

    cards = data.get("cards") if isinstance(data, dict) else None
    if not isinstance(cards, list):
        return {}

    json_totals: dict[int, int] = {}
    for entry in cards:
        set_code = entry.get("set_code")
        card_number = entry.get("card_number")
        quantity = entry.get("quantity_in_deck")
        if (
            not set_code
            or not card_number
            or not isinstance(quantity, int)
            or quantity < 1
        ):
            continue
        catalog_card = (
            db.query(models.CardCatalog)
            .filter(
                models.CardCatalog.set_code == set_code,
                models.CardCatalog.card_number == card_number,
            )
            .first()
        )
        if not catalog_card:
            continue
        json_totals[catalog_card.id] = json_totals.get(catalog_card.id, 0) + quantity
    return json_totals


def _diff_entries(baseline: dict[int, int], target: dict[int, int]) -> dict[int, int]:
    """catalog_id -> quantity_delta needed to turn `baseline` (the deck's
    current cards) into `target` (a pasted/uploaded decklist) -- a card at a
    higher quantity in target becomes a positive delta, a card missing or
    lower in target becomes a negative delta, an unchanged card is left out
    entirely."""
    deltas: dict[int, int] = {}
    for catalog_id, target_qty in target.items():
        base = baseline.get(catalog_id, 0)
        if target_qty != base:
            deltas[catalog_id] = target_qty - base
    for catalog_id, base in baseline.items():
        if catalog_id not in target and base > 0:
            deltas[catalog_id] = -base
    return deltas


def _validate_delta(
    catalog_card: models.CardCatalog, baseline_qty: int, quantity_delta: int
) -> int:
    """Validates a single entry's resulting quantity (baseline + delta) stays
    within 0-4 (Basic Energy unlimited) -- see data-model.md's "Draft entry
    result stays in range". Returns the resulting quantity."""
    result_qty = baseline_qty + quantity_delta
    if result_qty < 0:
        raise HTTPException(
            status_code=400,
            detail=f'Can\'t remove more copies of "{catalog_card.name}" than the '
            f"{baseline_qty} currently in the deck",
        )
    if result_qty > MAX_COPIES_PER_CARD and not _is_basic_energy(catalog_card):
        raise HTTPException(
            status_code=400,
            detail=f'Max {MAX_COPIES_PER_CARD} copies of "{catalog_card.name}" per deck',
        )
    return result_qty


def _entry_out(
    db: Session,
    deck: models.Deck,
    baseline: dict[tuple[int, str], int],
    entry: models.DeckUpgradeDraftCard,
    language: str | None = None,
) -> schemas.DeckUpgradeDraftEntryOut:
    catalog_card = entry.catalog_card
    baseline_qty = baseline.get((entry.catalog_id, entry.variant_type), 0)
    owned_card = _owned_card_for(db, deck.user_id, entry.catalog_id)
    owned, available = _owned_and_available_for(db, owned_card, entry.variant_type)
    # One copy out of whatever's free is always assumed reserved for the
    # binder (classeur) rather than free for this deck -- same rule the
    # draft's own export modes use (see _draft_entries_for_export).
    available = max(available - 1, 0)
    return schemas.DeckUpgradeDraftEntryOut(
        catalog_id=entry.catalog_id,
        variant_type=entry.variant_type,
        name=resolve_display_name(catalog_card, language),
        set_name=resolve_set_name(catalog_card, language),
        image_path=resolve_image_path(catalog_card, language),
        supertype=catalog_card.supertype,
        baseline_quantity=baseline_qty,
        quantity_delta=entry.quantity_delta,
        result_quantity=baseline_qty + entry.quantity_delta,
        owned=owned,
        available=available,
    )


def _result_cards(
    db: Session,
    deck: models.Deck,
    entries: list[models.DeckUpgradeDraftCard],
    language: str | None = None,
) -> list[schemas.DeckUpgradeDraftResultCard]:
    """The deck's cards as they'd look with every entry in `entries` applied
    -- what the draft modal's "Result" column shows."""
    delta_map = {(e.catalog_id, e.variant_type): e.quantity_delta for e in entries}
    baseline_dc = {(dc.card.catalog_id, dc.variant_type): dc for dc in deck.deck_cards}
    keys = set(baseline_dc) | set(delta_map)

    results: list[schemas.DeckUpgradeDraftResultCard] = []
    for catalog_id, variant_type in keys:
        dc = baseline_dc.get((catalog_id, variant_type))
        baseline_qty = dc.quantity_in_deck if dc else 0
        result_qty = baseline_qty + delta_map.get((catalog_id, variant_type), 0)
        if result_qty <= 0:
            continue
        catalog_card = (
            dc.card.catalog_card if dc else db.get(models.CardCatalog, catalog_id)
        )
        results.append(
            schemas.DeckUpgradeDraftResultCard(
                catalog_id=catalog_id,
                variant_type=variant_type,
                name=resolve_display_name(catalog_card, language),
                set_name=resolve_set_name(catalog_card, language),
                image_path=resolve_image_path(catalog_card, language),
                supertype=catalog_card.supertype,
                quantity_in_deck=result_qty,
            )
        )
    return results


def _to_draft_out(
    db: Session, draft: models.DeckUpgradeDraft
) -> schemas.DeckUpgradeDraftOut:
    entry_count = (
        db.query(models.DeckUpgradeDraftCard)
        .filter(models.DeckUpgradeDraftCard.draft_id == draft.id)
        .count()
    )
    return schemas.DeckUpgradeDraftOut(
        id=draft.id,
        deck_id=draft.deck_id,
        name=draft.name,
        created_at=draft.created_at,
        updated_at=draft.updated_at,
        entry_count=entry_count,
    )


def _to_draft_detail_out(
    db: Session,
    deck: models.Deck,
    draft: models.DeckUpgradeDraft,
    language: str | None = None,
) -> schemas.DeckUpgradeDraftDetailOut:
    baseline = _current_quantities(deck)
    entries = (
        db.query(models.DeckUpgradeDraftCard)
        .filter(models.DeckUpgradeDraftCard.draft_id == draft.id)
        .options(joinedload(models.DeckUpgradeDraftCard.catalog_card))
        .all()
    )
    entry_outs = [_entry_out(db, deck, baseline, e, language) for e in entries]
    result_total = sum(baseline.values()) + sum(e.quantity_delta for e in entries)
    can_apply = (
        bool(entry_outs)
        and result_total <= MAX_DECK_SIZE
        and all(
            eo.quantity_delta <= 0 or eo.quantity_delta <= eo.available
            for eo in entry_outs
        )
    )
    return schemas.DeckUpgradeDraftDetailOut(
        id=draft.id,
        deck_id=draft.deck_id,
        name=draft.name,
        created_at=draft.created_at,
        updated_at=draft.updated_at,
        current_cards=_to_deck_detail_out(db, deck, language).cards,
        entries=entry_outs,
        result_cards=_result_cards(db, deck, entries, language),
        result_total=result_total,
        can_apply=can_apply,
    )


@router.get("", response_model=list[schemas.DeckUpgradeDraftOut])
def list_drafts(
    deck_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    drafts = (
        db.query(models.DeckUpgradeDraft)
        .filter(models.DeckUpgradeDraft.deck_id == deck.id)
        .order_by(models.DeckUpgradeDraft.updated_at.desc())
        .all()
    )
    return [_to_draft_out(db, d) for d in drafts]


@router.post("", response_model=schemas.DeckUpgradeDraftDetailOut, status_code=201)
def create_draft(
    deck_id: int,
    payload: schemas.DeckUpgradeDraftCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="A draft name is required")
    if (
        db.query(models.DeckUpgradeDraft)
        .filter(
            models.DeckUpgradeDraft.deck_id == deck.id,
            models.DeckUpgradeDraft.name == name,
        )
        .first()
    ):
        raise HTTPException(
            status_code=400, detail="A draft with this name already exists"
        )

    deltas: dict[int, int] = {}
    if payload.decklist_text and payload.decklist_text.strip():
        target_totals = _parse_target_totals(db, payload.decklist_text)
        baseline = _current_standard_quantities(deck)
        deltas = _diff_entries(baseline, target_totals)
        for catalog_id, delta in deltas.items():
            catalog_card = db.get(models.CardCatalog, catalog_id)
            _validate_delta(catalog_card, baseline.get(catalog_id, 0), delta)

    draft = models.DeckUpgradeDraft(deck_id=deck.id, name=name)
    db.add(draft)
    db.flush()
    for catalog_id, delta in deltas.items():
        db.add(
            models.DeckUpgradeDraftCard(
                draft_id=draft.id,
                catalog_id=catalog_id,
                variant_type="standard",
                quantity_delta=delta,
            )
        )
    db.commit()
    db.refresh(draft)
    return _to_draft_detail_out(db, deck, draft, current_user.language)


@router.get("/{draft_id}", response_model=schemas.DeckUpgradeDraftDetailOut)
def get_draft(
    deck_id: int,
    draft_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    draft = _get_owned_draft_or_404(db, deck, draft_id)
    return _to_draft_detail_out(db, deck, draft, current_user.language)


def _draft_entries_for_export(
    db: Session, deck: models.Deck, draft: models.DeckUpgradeDraft, mode: str
) -> list[tuple[models.CardCatalog, int]]:
    """catalog card + quantity for every positive-delta entry the draft
    proposes adding -- see data-model.md's "Missing-cards export". Negative
    deltas (proposed removals) are never included -- there's nothing to
    acquire for those. "full" exports every positive delta at its full
    proposed quantity; "missing"/"not_available"/"reserve_singles" export
    only the remaining shortfall against owned/available copies (and drop
    the entry entirely once that shortfall is covered). "reserve_singles" is
    like "not_available" but additionally reserves one copy out of whatever's
    available (floored at 0) -- that one copy is assumed kept in the binder
    to complete the set rather than free to use in a deck."""
    entries = (
        db.query(models.DeckUpgradeDraftCard)
        .filter(models.DeckUpgradeDraftCard.draft_id == draft.id)
        .options(joinedload(models.DeckUpgradeDraftCard.catalog_card))
        .all()
    )
    kept = []
    for entry in entries:
        if entry.quantity_delta <= 0:
            continue
        if mode == "full":
            kept.append((entry.catalog_card, entry.quantity_delta))
            continue
        owned, available = _owned_and_available_for(
            db,
            _owned_card_for(db, deck.user_id, entry.catalog_id),
            entry.variant_type,
        )
        if mode == "missing":
            if owned >= entry.quantity_delta:
                continue
            kept.append((entry.catalog_card, entry.quantity_delta - owned))
        else:
            if mode == "reserve_singles":
                available = max(available - 1, 0)
            if available >= entry.quantity_delta:
                continue
            kept.append((entry.catalog_card, entry.quantity_delta - available))
    return kept


@router.get("/{draft_id}/export/text", response_class=Response)
def export_draft_text(
    deck_id: int,
    draft_id: int,
    format: str = Query(..., pattern="^(tcgplayer|cardmarket)$"),
    mode: str = Query(..., pattern="^(missing|not_available|reserve_singles|full)$"),
    include_sets: bool = Query(True),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Renders the cards a draft still needs (positive-delta entries whose
    shortfall against owned/available copies is > 0) as a copyable
    TCGplayer/PTCGL or Cardmarket decklist -- same renderers as the deck's
    own `/export/text` (see decks.py) and the Decklist Converter. See
    `_draft_entries_for_export` for what each `mode` keeps.
    `include_sets` only affects the Cardmarket renderer (TCGplayer always
    prints set code + number)."""
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    draft = _get_owned_draft_or_404(db, deck, draft_id)
    kept = _draft_entries_for_export(db, deck, draft, mode)

    entries = [
        decklist_convert.ConvertedEntry(
            quantity=quantity,
            raw_line="",
            matched=True,
            name=catalog_card.name,
            set_name=decklist_convert.clean_set_name(catalog_card.set_name),
            set_code=catalog_card.set_code,
            card_number=catalog_card.card_number,
            image_path=catalog_card.image_path,
            catalog_id=catalog_card.id,
            supertype=catalog_card.supertype,
            **decklist_convert.cardmarket_move_names(catalog_card),
        )
        for catalog_card, quantity in kept
    ]
    text = (
        decklist_convert.render_tcgplayer(entries)
        if format == "tcgplayer"
        else decklist_convert.render_cardmarket(entries, include_sets=include_sets)
    )
    return Response(content=text, media_type="text/plain")


@router.put("/{draft_id}", response_model=schemas.DeckUpgradeDraftOut)
def rename_draft(
    deck_id: int,
    draft_id: int,
    payload: schemas.DeckUpgradeDraftUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    draft = _get_owned_draft_or_404(db, deck, draft_id)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="A draft name is required")
    if name != draft.name and (
        db.query(models.DeckUpgradeDraft)
        .filter(
            models.DeckUpgradeDraft.deck_id == deck.id,
            models.DeckUpgradeDraft.name == name,
        )
        .first()
    ):
        raise HTTPException(
            status_code=400, detail="A draft with this name already exists"
        )
    draft.name = name
    db.commit()
    db.refresh(draft)
    return _to_draft_out(db, draft)


@router.delete("/{draft_id}", status_code=204)
def delete_draft(
    deck_id: int,
    draft_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    draft = _get_owned_draft_or_404(db, deck, draft_id)
    db.delete(draft)
    db.commit()


@router.put("/{draft_id}/paste", response_model=schemas.DeckUpgradeDraftDetailOut)
def replace_draft_from_paste(
    deck_id: int,
    draft_id: int,
    payload: schemas.DeckUpgradeDraftPasteRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Replaces the draft's entries with the diff between the deck's current
    cards and a freshly pasted/uploaded target decklist (TCGplayer/PTCGL,
    Cardmarket, or a deck-export JSON) -- see _parse_target_totals/_diff_entries."""
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    draft = _get_owned_draft_or_404(db, deck, draft_id)

    target_totals = _parse_target_totals(db, payload.decklist_text)
    if not target_totals:
        raise HTTPException(
            status_code=400, detail="No cards could be matched in the pasted text"
        )

    baseline = _current_standard_quantities(deck)
    deltas = _diff_entries(baseline, target_totals)
    for catalog_id, delta in deltas.items():
        catalog_card = db.get(models.CardCatalog, catalog_id)
        _validate_delta(catalog_card, baseline.get(catalog_id, 0), delta)

    db.query(models.DeckUpgradeDraftCard).filter(
        models.DeckUpgradeDraftCard.draft_id == draft.id
    ).delete()
    for catalog_id, delta in deltas.items():
        db.add(
            models.DeckUpgradeDraftCard(
                draft_id=draft.id,
                catalog_id=catalog_id,
                variant_type="standard",
                quantity_delta=delta,
            )
        )
    draft.updated_at = _now()
    db.commit()
    db.refresh(draft)
    return _to_draft_detail_out(db, deck, draft, current_user.language)


@router.put(
    "/{draft_id}/entries/{catalog_id}", response_model=schemas.DeckUpgradeDraftDetailOut
)
def upsert_draft_entry(
    deck_id: int,
    draft_id: int,
    catalog_id: int,
    payload: schemas.DeckUpgradeDraftEntryUpdate,
    variant_type: str = Query("standard"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Adds or edits a single proposed add/remove line for one print variant.
    A delta that nets the card back to its current deck quantity removes the
    entry instead of storing a zero delta."""
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    draft = _get_owned_draft_or_404(db, deck, draft_id)
    catalog_card = db.get(models.CardCatalog, catalog_id)
    if not catalog_card:
        raise HTTPException(status_code=404, detail="Card not found in catalog")
    if payload.quantity_delta == 0:
        raise HTTPException(status_code=400, detail="quantity_delta must be nonzero")
    card_variants.check_variant_type(db, catalog_id, variant_type)

    baseline_qty = _current_quantities(deck).get((catalog_id, variant_type), 0)
    _validate_delta(catalog_card, baseline_qty, payload.quantity_delta)

    entry = (
        db.query(models.DeckUpgradeDraftCard)
        .filter(
            models.DeckUpgradeDraftCard.draft_id == draft.id,
            models.DeckUpgradeDraftCard.catalog_id == catalog_id,
            models.DeckUpgradeDraftCard.variant_type == variant_type,
        )
        .first()
    )
    if entry:
        entry.quantity_delta = payload.quantity_delta
    else:
        db.add(
            models.DeckUpgradeDraftCard(
                draft_id=draft.id,
                catalog_id=catalog_id,
                variant_type=variant_type,
                quantity_delta=payload.quantity_delta,
            )
        )
    draft.updated_at = _now()
    db.commit()
    db.refresh(draft)
    return _to_draft_detail_out(db, deck, draft, current_user.language)


@router.delete(
    "/{draft_id}/entries/{catalog_id}", response_model=schemas.DeckUpgradeDraftDetailOut
)
def remove_draft_entry(
    deck_id: int,
    draft_id: int,
    catalog_id: int,
    variant_type: str = Query("standard"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    draft = _get_owned_draft_or_404(db, deck, draft_id)
    entry = (
        db.query(models.DeckUpgradeDraftCard)
        .filter(
            models.DeckUpgradeDraftCard.draft_id == draft.id,
            models.DeckUpgradeDraftCard.catalog_id == catalog_id,
            models.DeckUpgradeDraftCard.variant_type == variant_type,
        )
        .first()
    )
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found in this draft")
    db.delete(entry)
    draft.updated_at = _now()
    db.commit()
    db.refresh(draft)
    return _to_draft_detail_out(db, deck, draft, current_user.language)


@router.post("/{draft_id}/apply", response_model=schemas.DeckDetailOut)
def apply_draft(
    deck_id: int,
    draft_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Applies every entry in the draft to the real deck in one all-or-nothing
    transaction, re-validating the normal deck-building rules (60-card total,
    4-copy cap, availability) against the deck's *current* state rather than
    trusting whatever was true when the draft was last edited -- see
    data-model.md's "Applying a draft re-validates and consumes it". On
    success each change is logged to deck_history like a manual edit and the
    draft is deleted (applying consumes it); on failure nothing is written
    and the draft is left untouched."""
    deck = _get_owned_normal_deck_or_404(db, deck_id, current_user.id)
    draft = _get_owned_draft_or_404(db, deck, draft_id)
    entries = (
        db.query(models.DeckUpgradeDraftCard)
        .filter(models.DeckUpgradeDraftCard.draft_id == draft.id)
        .options(joinedload(models.DeckUpgradeDraftCard.catalog_card))
        .all()
    )
    if not entries:
        raise HTTPException(
            status_code=400, detail="This draft has no proposed changes"
        )

    deck_total = _deck_total(db, deck.id)
    card_running_totals: dict[int, int] = {}
    planned: list[
        tuple[
            models.DeckCard | None,
            models.Card | None,
            models.CardCatalog,
            str,
            int,
            int,
        ]
    ] = []

    for entry in entries:
        catalog_card = entry.catalog_card
        variant_type = entry.variant_type
        card = _owned_card_for(db, current_user.id, entry.catalog_id)
        existing_dc = (
            db.query(models.DeckCard)
            .filter(
                models.DeckCard.deck_id == deck.id,
                models.DeckCard.card_id == card.id,
                models.DeckCard.variant_type == variant_type,
            )
            .first()
            if card
            else None
        )
        old_qty = existing_dc.quantity_in_deck if existing_dc else 0
        new_qty = old_qty + entry.quantity_delta

        if new_qty < 0:
            raise HTTPException(
                status_code=400,
                detail=f"Draft is out of date: the deck no longer has {old_qty} copies of "
                f'"{catalog_card.name}" to remove',
            )
        if card:
            card_running_totals.setdefault(
                card.id, _card_total_in_deck(db, deck.id, card.id)
            )
            card_new_total = card_running_totals[card.id] - old_qty + new_qty
            if card_new_total > MAX_COPIES_PER_CARD and not _is_basic_energy(
                catalog_card
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f'Max {MAX_COPIES_PER_CARD} copies of "{catalog_card.name}" per deck',
                )
            card_running_totals[card.id] = card_new_total
        elif new_qty > MAX_COPIES_PER_CARD and not _is_basic_energy(catalog_card):
            raise HTTPException(
                status_code=400,
                detail=f'Max {MAX_COPIES_PER_CARD} copies of "{catalog_card.name}" per deck',
            )
        if entry.quantity_delta > 0:
            if not card:
                raise HTTPException(
                    status_code=400,
                    detail=f'Card "{catalog_card.name}" is not in your collection',
                )
            variant_quantity = _variant_quantity(card, variant_type)
            allocated = _allocated_for(db, card.id, variant_type)
            available = variant_quantity - allocated + old_qty
            # Same binder-reservation rule as the draft's own display/export
            # (see _entry_out/_draft_entries_for_export): one copy out of
            # whatever's free is reserved for the classeur, not usable to
            # fill this deck.
            available = max(available - 1, 0)
            if new_qty > available:
                raise HTTPException(
                    status_code=400,
                    detail=f'Only {available} copies of "{catalog_card.name}" ({variant_type}) available',
                )

        deck_total += new_qty - old_qty
        planned.append(
            (existing_dc, card, catalog_card, variant_type, old_qty, new_qty)
        )

    if deck_total > MAX_DECK_SIZE:
        raise HTTPException(
            status_code=400, detail=f"Deck cannot exceed {MAX_DECK_SIZE} cards"
        )

    for existing_dc, card, catalog_card, variant_type, old_qty, new_qty in planned:
        if new_qty == 0:
            _log_deck_history(
                db,
                deck.id,
                "card_removed",
                detail=catalog_card.name,
                old_value=str(old_qty),
                variant_type=variant_type,
            )
            db.delete(existing_dc)
        elif existing_dc:
            existing_dc.quantity_in_deck = new_qty
            _log_deck_history(
                db,
                deck.id,
                "card_quantity_changed",
                detail=catalog_card.name,
                old_value=str(old_qty),
                new_value=str(new_qty),
                variant_type=variant_type,
            )
        else:
            db.add(
                models.DeckCard(
                    deck_id=deck.id,
                    card_id=card.id,
                    variant_type=variant_type,
                    quantity_in_deck=new_qty,
                )
            )
            _log_deck_history(
                db,
                deck.id,
                "card_added",
                detail=catalog_card.name,
                new_value=str(new_qty),
                variant_type=variant_type,
            )

    db.delete(draft)
    db.flush()
    _recompute_has_wdc_cards(db, deck.id)
    db.commit()
    db.refresh(deck)
    return _to_deck_detail_out(db, deck, current_user.language)
