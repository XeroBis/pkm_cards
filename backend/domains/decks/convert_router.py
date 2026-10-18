from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from core.auth import require_auth
from core.database import get_db
from domains.decks import conversion as decklist_convert
from domains.shared import schemas

router = APIRouter(
    prefix="/api/convert", tags=["convert"], dependencies=[Depends(require_auth)]
)


@router.post("/decklist", response_model=schemas.DecklistConvertResponse)
def convert_decklist(
    payload: schemas.DecklistConvertRequest, db: Session = Depends(get_db)
):
    """Auto-detects whether the pasted text is TCGplayer/PTCGL or Cardmarket
    format, matches every line against card_catalog, and returns the
    converted text in the other format alongside the matched card list (see
    documentation/features.md's "Decklist Converter"). Read-only -- never
    writes to card_catalog/cards/decks."""
    detected = decklist_convert.detect_format(payload.text)
    if detected is None:
        return schemas.DecklistConvertResponse(
            detected_format=None, converted_text="", entries=[]
        )

    if detected == "tcgplayer":
        entries = decklist_convert.parse_tcgplayer(db, payload.text)
        converted_text = decklist_convert.render_cardmarket(
            entries, include_sets=payload.include_sets
        )
    else:
        entries = decklist_convert.parse_cardmarket(db, payload.text)
        converted_text = decklist_convert.render_tcgplayer(entries)

    return schemas.DecklistConvertResponse(
        detected_format=detected,
        converted_text=converted_text,
        entries=[
            schemas.DecklistConvertEntry(
                quantity=e.quantity,
                matched=e.matched,
                name=e.name,
                set_name=e.set_name,
                set_code=e.set_code,
                card_number=e.card_number,
                image_path=e.image_path,
                catalog_id=e.catalog_id,
            )
            for e in entries
        ],
    )
