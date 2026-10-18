import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from core.auth import get_current_user, require_auth
from core.database import get_db
from domains.decks import conversion as decklist_convert
from domains.shared import models, schemas

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/shopping-lists",
    tags=["shopping-lists"],
    dependencies=[Depends(require_auth)],
)


def _get_owned_shopping_list_or_404(
    db: Session, shopping_list_id: int, user_id: int
) -> models.ShoppingList:
    shopping_list = (
        db.query(models.ShoppingList)
        .options(
            selectinload(models.ShoppingList.cards).selectinload(
                models.ShoppingListCard.catalog_card
            )
        )
        .filter(
            models.ShoppingList.id == shopping_list_id,
            models.ShoppingList.user_id == user_id,
        )
        .first()
    )
    if not shopping_list:
        raise HTTPException(status_code=404, detail="Shopping list not found")
    return shopping_list


def _card_out(card: models.ShoppingListCard) -> schemas.ShoppingListCardOut:
    catalog_card = card.catalog_card
    return schemas.ShoppingListCardOut(
        id=card.id,
        catalog_id=card.catalog_id,
        name=catalog_card.name,
        display_name=catalog_card.display_name or catalog_card.name,
        set_name=catalog_card.set_name,
        image_path=catalog_card.image_path,
        image_path_fr=catalog_card.image_path_fr,
        quantity_needed=card.quantity_needed,
        quantity_owned=card.quantity_owned,
    )


def _detail_out(shopping_list: models.ShoppingList) -> schemas.ShoppingListDetailOut:
    cards = [_card_out(card) for card in shopping_list.cards]
    fully_got = sum(1 for card in cards if card.quantity_owned == card.quantity_needed)
    return schemas.ShoppingListDetailOut(
        id=shopping_list.id,
        name=shopping_list.name,
        created_at=shopping_list.created_at,
        updated_at=shopping_list.updated_at,
        total_cards=len(cards),
        total_quantity_needed=sum(card.quantity_needed for card in cards),
        fully_got_cards=fully_got,
        cards=cards,
    )


def _parse_and_match(db: Session, decklist_text: str) -> tuple[dict[int, int], int]:
    """catalog_id -> total requested quantity, from the matched lines of a
    pasted decklist (tcgplayer/PTCGL or Cardmarket format, auto-detected),
    plus how many recognized lines couldn't be matched -- header/malformed
    lines never become an entry at all here (decklist_convert.parse_*()
    already drops those), so this count only reflects genuine "recognized
    but no card_catalog match" lines. Returns ({}, 0) if there's no text or
    the format can't be detected."""
    if not decklist_text or not decklist_text.strip():
        return {}, 0
    detected = decklist_convert.detect_format(decklist_text)
    if detected is None:
        return {}, 0
    if detected == "tcgplayer":
        entries = decklist_convert.parse_tcgplayer(db, decklist_text)
    else:
        entries = decklist_convert.parse_cardmarket(db, decklist_text)

    totals: dict[int, int] = {}
    skipped = 0
    for entry in entries:
        if entry.matched and entry.catalog_id is not None:
            totals[entry.catalog_id] = totals.get(entry.catalog_id, 0) + entry.quantity
        else:
            skipped += 1
    return totals, skipped


def _merge_entries_into_list(
    db: Session, shopping_list: models.ShoppingList, catalog_totals: dict[int, int]
) -> None:
    """Adds each catalog_id's parsed quantity onto quantity_needed for a card
    already in the list (quantity_owned untouched), or creates a new row at
    quantity_owned=0 -- see data-model.md's "Pasting into an existing list
    merges"."""
    existing_by_catalog_id = {card.catalog_id: card for card in shopping_list.cards}
    for catalog_id, quantity in catalog_totals.items():
        existing = existing_by_catalog_id.get(catalog_id)
        if existing:
            existing.quantity_needed += quantity
        else:
            db.add(
                models.ShoppingListCard(
                    shopping_list_id=shopping_list.id,
                    catalog_id=catalog_id,
                    quantity_needed=quantity,
                    quantity_owned=0,
                )
            )


@router.get("", response_model=list[schemas.ShoppingListOut])
def list_shopping_lists(
    db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    shopping_lists = (
        db.query(models.ShoppingList)
        .options(
            selectinload(models.ShoppingList.cards).selectinload(
                models.ShoppingListCard.catalog_card
            )
        )
        .filter(models.ShoppingList.user_id == user.id)
        .order_by(models.ShoppingList.created_at.desc())
        .all()
    )
    return [_detail_out(sl) for sl in shopping_lists]


@router.post("", response_model=schemas.ShoppingListPasteResult, status_code=201)
def create_shopping_list(
    payload: schemas.ShoppingListCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    existing = (
        db.query(models.ShoppingList)
        .filter(
            models.ShoppingList.user_id == user.id,
            models.ShoppingList.name == payload.name,
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=400, detail="A shopping list with this name already exists"
        )

    shopping_list = models.ShoppingList(user_id=user.id, name=payload.name)
    db.add(shopping_list)
    db.flush()

    lines_added = 0
    lines_skipped = 0
    if payload.decklist_text and payload.decklist_text.strip():
        catalog_totals, lines_skipped = _parse_and_match(db, payload.decklist_text)
        lines_added = len(catalog_totals)
        _merge_entries_into_list(db, shopping_list, catalog_totals)

    db.commit()
    db.refresh(shopping_list)
    return schemas.ShoppingListPasteResult(
        shopping_list=_detail_out(shopping_list),
        lines_added=lines_added,
        lines_skipped=lines_skipped,
    )


@router.get("/{shopping_list_id}", response_model=schemas.ShoppingListDetailOut)
def get_shopping_list(
    shopping_list_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    shopping_list = _get_owned_shopping_list_or_404(db, shopping_list_id, user.id)
    return _detail_out(shopping_list)


@router.put("/{shopping_list_id}", response_model=schemas.ShoppingListDetailOut)
def rename_shopping_list(
    shopping_list_id: int,
    payload: schemas.ShoppingListRename,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    shopping_list = _get_owned_shopping_list_or_404(db, shopping_list_id, user.id)
    existing = (
        db.query(models.ShoppingList)
        .filter(
            models.ShoppingList.user_id == user.id,
            models.ShoppingList.name == payload.name,
            models.ShoppingList.id != shopping_list_id,
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=400, detail="A shopping list with this name already exists"
        )
    shopping_list.name = payload.name
    db.commit()
    db.refresh(shopping_list)
    return _detail_out(shopping_list)


@router.delete("/{shopping_list_id}", status_code=204)
def delete_shopping_list(
    shopping_list_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    shopping_list = _get_owned_shopping_list_or_404(db, shopping_list_id, user.id)
    db.delete(shopping_list)
    db.commit()


@router.post(
    "/{shopping_list_id}/paste", response_model=schemas.ShoppingListPasteResult
)
def paste_into_shopping_list(
    shopping_list_id: int,
    payload: schemas.ShoppingListPasteRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    shopping_list = _get_owned_shopping_list_or_404(db, shopping_list_id, user.id)
    catalog_totals, lines_skipped = _parse_and_match(db, payload.decklist_text)
    if not catalog_totals:
        raise HTTPException(
            status_code=400, detail="No cards could be matched in the pasted text"
        )
    lines_added = len(catalog_totals)
    _merge_entries_into_list(db, shopping_list, catalog_totals)
    shopping_list.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(shopping_list)
    return schemas.ShoppingListPasteResult(
        shopping_list=_detail_out(shopping_list),
        lines_added=lines_added,
        lines_skipped=lines_skipped,
    )


@router.put(
    "/{shopping_list_id}/cards/{card_id}", response_model=schemas.ShoppingListCardOut
)
def update_shopping_list_card(
    shopping_list_id: int,
    card_id: int,
    payload: schemas.ShoppingListCardUpdate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    shopping_list = _get_owned_shopping_list_or_404(db, shopping_list_id, user.id)
    card = next((c for c in shopping_list.cards if c.id == card_id), None)
    if not card:
        raise HTTPException(status_code=404, detail="Card not found in this list")
    if payload.quantity_owned > card.quantity_needed:
        raise HTTPException(
            status_code=400,
            detail="Quantity owned can't exceed the quantity needed",
        )
    card.quantity_owned = payload.quantity_owned
    shopping_list.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(card)
    return _card_out(card)


@router.delete("/{shopping_list_id}/cards/{card_id}", status_code=204)
def remove_shopping_list_card(
    shopping_list_id: int,
    card_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    shopping_list = _get_owned_shopping_list_or_404(db, shopping_list_id, user.id)
    card = next((c for c in shopping_list.cards if c.id == card_id), None)
    if not card:
        raise HTTPException(status_code=404, detail="Card not found in this list")
    db.delete(card)
    db.commit()
