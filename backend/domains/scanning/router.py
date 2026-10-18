"""Card Scan's recognition endpoint. See documentation/features.md's
"Card Scan" and documentation/decisions.md's "Card Scan Recognition" for
the full user-facing/design rationale.

POST /api/scan/identify -- run once, when the user presses the scan
button. Crops the frame to the exact pixel rectangle the frontend sends
alongside it (left/top/right/bottom form fields) -- that rectangle is
whatever the frontend actually drew its on-screen guide box at for this
capture, computed in scan.component.ts's computeGuideBox() to fit the
camera's own aspect ratio (a landscape webcam and a portrait phone need
different box shapes/positions; the frontend works this out, the backend
just trusts it) -- then matches that crop against the catalog via CLIP
image-embedding similarity (catalog_refresh/clip_embed.py), searching only
the EN or FR embedding index per the `language` field the frontend's
scan-mode toggle sends. No detection of any kind -- the user aligns the
physical card to the on-screen guide themselves, so the backend can just
trust the box it's told about rather than trying to find the card in an
arbitrary frame (see decisions.md for why the earlier OCR- and
OpenCV-contour-based detection attempts were dropped in favor of this).

When nothing clears clip_embed.MATCH_SIMILARITY_THRESHOLD, the response
still isn't a flat "no match": it carries up to clip_embed.CANDIDATE_COUNT
candidates (each a full ScanCandidate, at or above the lower
clip_embed.CANDIDATE_SIMILARITY_THRESHOLD) so the frontend can offer a
manual pick instead (see documentation/decisions.md's "Card Scan
Recognition").

Read-only: never writes to `cards`. Adding a newly-identified card still
goes through the existing Browse/Collection "Add to collection" flow.
"""

import io
import logging
from typing import Literal

from fastapi import APIRouter, Depends, Form, UploadFile
from PIL import Image
from sqlalchemy.orm import Session

from core.auth import get_current_user, require_auth
from core.database import get_db
from domains.catalog.refresh import clip_embed
from domains.shared import card_variants, models, schemas

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/scan", tags=["scan"], dependencies=[Depends(require_auth)]
)

# A physical card is 63mm x 88mm, so its short/long side ratio is ~0.716 --
# used only as a sanity-clamped fallback (see _clamped_crop_box()) for a
# request that somehow omits the guide box fields; the real box always
# comes from the frontend (see this module's docstring).
CARD_ASPECT_RATIO = 63 / 88


def _clamped_crop_box(
    image: Image.Image,
    left: float | None,
    top: float | None,
    right: float | None,
    bottom: float | None,
) -> tuple[int, int, int, int]:
    """Clamps the frontend-supplied guide-box pixel coordinates to the
    frame's own bounds -- or, if any are missing (an old cached frontend
    build, a direct API call), falls back to a centered box at
    CARD_ASPECT_RATIO covering 70% of the frame's width, matching what the
    frontend itself draws by default."""
    if left is None or top is None or right is None or bottom is None:
        width = int(image.width * 0.7)
        height = int(width / CARD_ASPECT_RATIO)
        left, top = (image.width - width) // 2, (image.height - height) // 2
        right, bottom = left + width, top + height
    return (
        max(0, int(left)),
        max(0, int(top)),
        min(image.width, int(right)),
        min(image.height, int(bottom)),
    )


def _owned_variants(
    db: Session, user_id: int, catalog_id: int
) -> list[schemas.ScanVariantQuantity]:
    """Owned quantity per print variant actually held (standard, reverse,
    ball patterns...), omitting variants owned in 0 copies -- see
    data-model.md's `card_variant_quantities`. Deliberately not summed into
    a single total: a scanned card may be a reverse print while the
    collection also holds standard copies, and collapsing those into one
    number hides which physical print is actually in hand."""
    card = (
        db.query(models.Card)
        .filter(models.Card.user_id == user_id, models.Card.catalog_id == catalog_id)
        .first()
    )
    if card is None:
        return []
    order = {
        variant_type: i
        for i, variant_type in enumerate(card_variants.ALL_VARIANT_TYPES)
    }
    return [
        schemas.ScanVariantQuantity(variant_type=vq.variant_type, quantity=vq.quantity)
        for vq in sorted(card.variant_quantities, key=lambda vq: order[vq.variant_type])
        if vq.quantity > 0
    ]


@router.post("/identify", response_model=schemas.ScanResult)
def identify_card(
    frame: UploadFile,
    language: Literal["en", "fr"] = Form(),
    left: float | None = Form(default=None),
    top: float | None = Form(default=None),
    right: float | None = Form(default=None),
    bottom: float | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    image = Image.open(io.BytesIO(frame.file.read())).convert("RGB")
    crop_box = _clamped_crop_box(image, left, top, right, bottom)
    crop = image.crop(crop_box)
    logger.info(
        "Card Scan CLIP: using guide-rect crop=%r, language=%s", crop_box, language
    )

    embedding = clip_embed.compute_embedding_from_image(crop)
    closest = (
        clip_embed.find_closest_match(embedding, language)
        if embedding is not None
        else None
    )

    if closest is None:
        candidate_pairs = (
            clip_embed.find_top_candidates(embedding, language)
            if embedding is not None
            else []
        )
        logger.info(
            "Card Scan CLIP: no catalog embedding within threshold, %d candidate(s) above %.2f (language=%s, %d embeddings loaded)",
            len(candidate_pairs),
            clip_embed.CANDIDATE_SIMILARITY_THRESHOLD,
            language,
            clip_embed.embedding_count(language),
        )
        candidates = []
        for candidate_id, _similarity in candidate_pairs:
            candidate_card = db.get(models.CardCatalog, candidate_id)
            candidate_variants = _owned_variants(db, current_user.id, candidate_card.id)
            candidates.append(
                schemas.ScanCandidate(
                    card=schemas.ScanCard.model_validate(candidate_card),
                    owned=len(candidate_variants) > 0,
                    variants=candidate_variants,
                )
            )
        return schemas.ScanResult(matched=False, candidates=candidates)

    catalog_id, similarity = closest
    matched = db.get(models.CardCatalog, catalog_id)
    logger.info(
        "Card Scan CLIP: matched catalog_id=%s at similarity=%.4f (language=%s)",
        catalog_id,
        similarity,
        language,
    )
    variants = _owned_variants(db, current_user.id, matched.id)
    return schemas.ScanResult(
        matched=True,
        card=schemas.ScanCard.model_validate(matched),
        owned=len(variants) > 0,
        variants=variants,
    )
