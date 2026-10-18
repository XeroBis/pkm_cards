import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session, joinedload

from core.auth import get_current_user, require_auth
from core.database import get_db
from domains.decks import conversion as decklist_convert
from domains.decks.router import _owned_and_available_for, _owned_card_for
from domains.decks.upgrades import _current_quantities
from domains.shared import models, schemas

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/drafts",
    tags=["deck-upgrade-drafts"],
    dependencies=[Depends(require_auth)],
)


@router.get("", response_model=list[schemas.DraftPickerItemOut])
def list_all_drafts(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Every Deck Upgrade Draft across all of the user's Normal decks, for
    the "combine drafts" export picker on the deck list page -- each row
    carries `result_total` (the deck's card count with that draft applied)
    so the picker can show a "45/60" style indicator per draft."""
    drafts = (
        db.query(models.DeckUpgradeDraft)
        .join(models.Deck, models.DeckUpgradeDraft.deck_id == models.Deck.id)
        .filter(
            models.Deck.user_id == current_user.id, models.Deck.deck_type == "normal"
        )
        .options(
            joinedload(models.DeckUpgradeDraft.deck),
            joinedload(models.DeckUpgradeDraft.entries),
        )
        .order_by(models.DeckUpgradeDraft.updated_at.desc())
        .all()
    )
    result = []
    for draft in drafts:
        baseline = _current_quantities(draft.deck)
        result_total = sum(baseline.values()) + sum(
            e.quantity_delta for e in draft.entries
        )
        result.append(
            schemas.DraftPickerItemOut(
                id=draft.id,
                deck_id=draft.deck_id,
                deck_name=draft.deck.name,
                name=draft.name,
                updated_at=draft.updated_at,
                result_total=result_total,
            )
        )
    return result


def _pooled_positive_entries(
    db: Session, user_id: int, draft_ids: list[int]
) -> dict[tuple[int, str], tuple[models.CardCatalog, int]]:
    """(catalog_id, variant_type) -> (catalog card, pooled quantity_delta),
    summing every positive-delta entry across all of `draft_ids` -- the
    shared demand a combined export's owned/available math is run against
    once, instead of once per draft (see documentation/data-model.md's
    "Combined draft export pools demand"). 404s if any draft doesn't exist
    or isn't owned by `user_id`."""
    pooled: dict[tuple[int, str], tuple[models.CardCatalog, int]] = {}
    for draft_id in draft_ids:
        draft = (
            db.query(models.DeckUpgradeDraft)
            .join(models.Deck, models.DeckUpgradeDraft.deck_id == models.Deck.id)
            .filter(
                models.DeckUpgradeDraft.id == draft_id,
                models.Deck.user_id == user_id,
            )
            .first()
        )
        if not draft:
            raise HTTPException(status_code=404, detail=f"Draft {draft_id} not found")
        entries = (
            db.query(models.DeckUpgradeDraftCard)
            .filter(models.DeckUpgradeDraftCard.draft_id == draft.id)
            .options(joinedload(models.DeckUpgradeDraftCard.catalog_card))
            .all()
        )
        for entry in entries:
            if entry.quantity_delta <= 0:
                continue
            key = (entry.catalog_id, entry.variant_type)
            catalog_card, total = pooled.get(key, (entry.catalog_card, 0))
            pooled[key] = (catalog_card, total + entry.quantity_delta)
    return pooled


def _multi_draft_entries_for_export(
    db: Session, user_id: int, draft_ids: list[int], mode: str
) -> list[tuple[models.CardCatalog, int]]:
    """Same shortfall logic as deck_upgrade_drafts._draft_entries_for_export,
    but run once against the *pooled* demand across every selected draft --
    a card wanted by two drafts is only checked against owned/available
    once, so the same owned copy can't cover both drafts' shortfalls
    independently."""
    pooled = _pooled_positive_entries(db, user_id, draft_ids)
    owned_card_cache: dict[int, models.Card | None] = {}
    kept: list[tuple[models.CardCatalog, int]] = []
    for (catalog_id, variant_type), (catalog_card, total_delta) in pooled.items():
        if mode == "full":
            kept.append((catalog_card, total_delta))
            continue
        if catalog_id not in owned_card_cache:
            owned_card_cache[catalog_id] = _owned_card_for(db, user_id, catalog_id)
        owned, available = _owned_and_available_for(
            db, owned_card_cache[catalog_id], variant_type
        )
        if mode == "missing":
            if owned >= total_delta:
                continue
            kept.append((catalog_card, total_delta - owned))
        else:
            if mode == "reserve_singles":
                available = max(available - 1, 0)
            if available >= total_delta:
                continue
            kept.append((catalog_card, total_delta - available))
    return kept


@router.post("/export/text", response_class=Response)
def export_multi_draft_text(
    payload: schemas.MultiDraftExportRequest,
    format: str = Query(..., pattern="^(tcgplayer|cardmarket)$"),
    mode: str = Query(..., pattern="^(missing|not_available|reserve_singles|full)$"),
    include_sets: bool = Query(True),
    language: str = Query("en", pattern="^(en|fr)$"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Combined "export missing" across multiple Deck Upgrade Drafts (which
    can belong to different decks) -- see
    `_multi_draft_entries_for_export`/`_pooled_positive_entries`. Same
    format/mode semantics and renderers as a single draft's
    `/decks/{deck_id}/drafts/{draft_id}/export/text`. `language` picks
    `card_catalog.display_name` (French, falling back to English) vs.
    `.name` (English) for each line, same picker/param as the Set detail
    page's "Export missing cards" modal -- independent of the account's own
    UI language preference."""
    kept = _multi_draft_entries_for_export(db, current_user.id, payload.draft_ids, mode)

    entries = [
        decklist_convert.ConvertedEntry(
            quantity=quantity,
            raw_line="",
            matched=True,
            name=catalog_card.display_name if language == "fr" else catalog_card.name,
            set_name=decklist_convert.clean_set_name(catalog_card.set_name),
            set_code=catalog_card.set_code,
            card_number=catalog_card.card_number,
            image_path=catalog_card.image_path,
            catalog_id=catalog_card.id,
            supertype=catalog_card.supertype,
            **decklist_convert.cardmarket_move_names(catalog_card, language),
        )
        for catalog_card, quantity in kept
    ]
    text = (
        decklist_convert.render_tcgplayer(entries)
        if format == "tcgplayer"
        else decklist_convert.render_cardmarket(entries, include_sets=include_sets)
    )
    return Response(content=text, media_type="text/plain")
