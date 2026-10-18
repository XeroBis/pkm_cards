import logging
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import Integer, and_, case, cast
from sqlalchemy.orm import Session, joinedload, selectinload

from core.auth import get_current_user, require_auth
from core.database import get_db
from domains.shared import card_variants, models, schemas

logger = logging.getLogger(__name__)

# Authenticated create/list/revoke endpoints, gated like every other
# per-user resource (see documentation/decisions.md's "Multi-user Data
# Ownership").
router = APIRouter(
    prefix="/api/shares", tags=["shares"], dependencies=[Depends(require_auth)]
)

# The one deliberately public router in this app -- no require_auth, no
# X-User-Id needed. Namespaced under /api/public/ (not /api/shares/) so
# vps-edge's nginx config can carve out a location block that skips its
# auth_request gate for this prefix specifically -- see
# documentation/decisions.md's "Set Sharing" for why this is a required,
# separate deploy-side change. Also covers card images for a shared set (see
# get_shared_image below) rather than opening up the already-gated
# /card-images/ mount -- it stays gated exactly as before, so a share link
# can only ever expose the one set's own scans/thumbnails/logo/symbol it's
# scoped to, never the full catalog.
public_router = APIRouter(prefix="/api/public/shares", tags=["shares"])

# The same single root app.py mounts as /card-images: every path the DB
# hands back (card_catalog.image_path/image_path_fr, card_catalog_variants'
# paths, the derived logo/symbol paths) is relative to it -- see
# documentation/architecture.md's static-assets section.
DATA_DIR = (Path(__file__).resolve().parents[2] / "data").resolve()

# Shared images are served token-scoped, not through vps-edge's gated
# /card-images/ mount, so a browser caching a shared thumbnail doesn't keep
# it reachable after the share is revoked/expires.
_NO_STORE = {"Cache-Control": "private, no-store"}


def _token() -> str:
    return secrets.token_urlsafe(24)


def _get_active_share_or_404(db: Session, token: str) -> models.SetShare:
    """An unknown, expired, or revoked token all 404 identically, so a stale
    link can't be used to probe which case it is -- see get_shared_set's
    docstring below, which this factors out of."""
    share = db.query(models.SetShare).filter(models.SetShare.token == token).first()
    if (
        not share
        or share.revoked_at is not None
        or share.expires_at <= datetime.now(UTC)
    ):
        raise HTTPException(status_code=404, detail="Share link not found")
    return share


def _get_owned_share_or_404(
    db: Session, share_id: int, user_id: int
) -> models.SetShare:
    share = db.get(models.SetShare, share_id)
    if not share or share.user_id != user_id:
        raise HTTPException(status_code=404, detail="Share not found")
    return share


def _share_out(db: Session, share: models.SetShare) -> schemas.ShareOut:
    set_name = (
        db.query(models.CardCatalog.set_name)
        .filter(models.CardCatalog.set_code == share.set_code)
        .limit(1)
        .scalar()
    )
    return schemas.ShareOut(
        id=share.id,
        set_code=share.set_code,
        set_name=set_name,
        token=share.token,
        created_at=share.created_at,
        expires_at=share.expires_at,
        revoked_at=share.revoked_at,
    )


@router.post("", response_model=schemas.ShareOut, status_code=201)
def create_share(
    payload: schemas.ShareCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if payload.duration_days not in schemas.SHARE_DURATION_DAYS:
        raise HTTPException(status_code=400, detail="Invalid share duration")

    set_exists = (
        db.query(models.CardCatalog.id)
        .filter(models.CardCatalog.set_code == payload.set_code)
        .first()
    )
    if not set_exists:
        raise HTTPException(status_code=404, detail="Set not found")

    share = models.SetShare(
        user_id=user.id,
        set_code=payload.set_code,
        token=_token(),
        expires_at=datetime.now(UTC) + timedelta(days=payload.duration_days),
    )
    db.add(share)
    db.commit()
    db.refresh(share)
    logger.info(
        "Share: user_id=%d created share id=%d for set %s (expires_at=%s)",
        user.id,
        share.id,
        share.set_code,
        share.expires_at,
    )
    return _share_out(db, share)


@router.get("", response_model=list[schemas.ShareOut])
def list_shares(
    db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    shares = (
        db.query(models.SetShare)
        .filter(models.SetShare.user_id == user.id)
        .order_by(models.SetShare.created_at.desc())
        .all()
    )
    return [_share_out(db, share) for share in shares]


@router.delete("/{share_id}", response_model=schemas.ShareOut)
def revoke_share(
    share_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    share = _get_owned_share_or_404(db, share_id, user.id)
    if share.revoked_at is None:
        share.revoked_at = datetime.now(UTC)
        db.commit()
        db.refresh(share)
        logger.info(
            "Share: user_id=%d revoked share id=%d for set %s",
            user.id,
            share.id,
            share.set_code,
        )
    return _share_out(db, share)


@public_router.get("/{token}", response_model=schemas.SharedSetOut)
def get_shared_set(token: str, db: Session = Depends(get_db)):
    """Public, unauthenticated read of one set's owned/missing cards for
    whoever created this link -- see documentation/features.md's "Share a
    set". Owned quantity is recomputed live, never a frozen snapshot."""
    share = _get_active_share_or_404(db, token)

    numeric_card_number = case(
        (
            models.CardCatalog.card_number.op("~")(r"^\d+$"),
            cast(models.CardCatalog.card_number, Integer),
        ),
        else_=None,
    )
    rows = (
        db.query(models.CardCatalog, models.Card)
        .outerjoin(
            models.Card,
            and_(
                models.Card.catalog_id == models.CardCatalog.id,
                models.Card.user_id == share.user_id,
            ),
        )
        .options(
            joinedload(models.Card.variant_quantities),
            selectinload(models.CardCatalog.variants),
        )
        .filter(models.CardCatalog.set_code == share.set_code)
        .order_by(numeric_card_number.nulls_last(), models.CardCatalog.card_number)
        .all()
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Share link not found")

    set_name = rows[0][0].set_name
    card_count = rows[0][0].card_count
    release_date = rows[0][0].release_date

    cards = [
        schemas.SharedSetCardOut(
            id=catalog.id,
            name=catalog.name,
            set_code=catalog.set_code,
            set_name=catalog.set_name,
            card_number=catalog.card_number,
            image_path=catalog.image_path,
            rarity=catalog.rarity,
            supertype=catalog.supertype,
            quantity_owned=(card_variants.total_quantity(card) if card else 0),
            variants=(
                [
                    schemas.CardVariantOut.model_validate(vq)
                    for vq in card.variant_quantities
                    if vq.quantity > 0
                ]
                if card
                else []
            ),
            print_variants=[
                schemas.CardCatalogVariantOut.model_validate(v)
                for v in catalog.variants
            ],
        )
        for catalog, card in rows
    ]

    return schemas.SharedSetOut(
        set_code=share.set_code,
        set_name=set_name,
        card_count=card_count,
        release_date=release_date,
        expires_at=share.expires_at,
        cards=cards,
    )


def _safe_file_in(root: Path, relative: str) -> Path:
    """Resolves `relative` under `root` and 404s on any attempt to escape it
    (e.g. a `../` segment) rather than raising -- callers can call this
    directly without a separate existence check first."""
    candidate = (root / relative).resolve()
    if root not in candidate.parents or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    return candidate


@public_router.get("/{token}/images/{relative_path:path}")
def get_shared_image(token: str, relative_path: str, db: Session = Depends(get_db)):
    """Serves one card scan (or its derived thumbnail, or a
    reverse-holo/ball-pattern variant scan) for an active share, scoped to
    that share's own set -- deliberately not a plain proxy to the
    already-gated `/card-images/` mount (see documentation/decisions.md's
    "Set Sharing"), so a share link can only ever reveal images for the one
    set it was created for, never the full catalog, and access dies the
    moment the share is revoked/expires rather than persisting in a
    browser's image cache.

    A thumbnail has no DB row of its own -- it sits at its card's own path
    with `cards/` swapped for `thumbnails/` (the same derivation
    `CatalogService.thumbnailUrl()` does on the authenticated side), so the
    ownership check is run against the `cards/` form."""
    share = _get_active_share_or_404(db, token)
    lookup = relative_path.replace("/thumbnails/", "/cards/")
    belongs_to_share = (
        db.query(models.CardCatalog.id)
        .filter(
            models.CardCatalog.set_code == share.set_code,
            (models.CardCatalog.image_path == lookup)
            | (models.CardCatalog.image_path_fr == lookup),
        )
        .first()
    )
    if not belongs_to_share:
        # Variant scans live in the same cards/ tree but are only recorded on
        # card_catalog_variants, so they need their own lookup.
        belongs_to_share = (
            db.query(models.CardCatalogVariant.id)
            .join(
                models.CardCatalog,
                models.CardCatalogVariant.card_catalog_id == models.CardCatalog.id,
            )
            .filter(
                models.CardCatalog.set_code == share.set_code,
                (models.CardCatalogVariant.image_path_fr == lookup)
                | (models.CardCatalogVariant.image_path_us == lookup),
            )
            .first()
        )
    if not belongs_to_share:
        raise HTTPException(status_code=404, detail="Image not found")
    file_path = _safe_file_in(DATA_DIR, relative_path)
    return FileResponse(file_path, headers=_NO_STORE)


def _set_series_or_404(db: Session, set_code: str) -> str:
    """A set's logo/symbol path is derived from its series + code (the same
    derivation domains/catalog/router.py's set listing does); set_shares
    stores only the code, so the series is looked up per request."""
    series = (
        db.query(models.CardCatalog.series)
        .filter(models.CardCatalog.set_code == set_code)
        .limit(1)
        .scalar()
    )
    if not series:
        raise HTTPException(status_code=404, detail="Image not found")
    return series


@public_router.get("/{token}/logo")
def get_shared_set_logo(token: str, db: Session = Depends(get_db)):
    share = _get_active_share_or_404(db, token)
    series = _set_series_or_404(db, share.set_code)
    code = share.set_code
    candidate = (DATA_DIR / f"{series}/{code}/{code}_logo_EN.png").resolve()
    # A handful of sets only ever resolved a French logo; the frontend falls
    # back to the symbol from here, so this is the last stop before 404.
    relative = (
        f"{series}/{code}/{code}_logo_EN.png"
        if candidate.is_file()
        else f"{series}/{code}/{code}_logo_FR.png"
    )
    file_path = _safe_file_in(DATA_DIR, relative)
    return FileResponse(file_path, headers=_NO_STORE)


@public_router.get("/{token}/symbol")
def get_shared_set_symbol(token: str, db: Session = Depends(get_db)):
    share = _get_active_share_or_404(db, token)
    series = _set_series_or_404(db, share.set_code)
    file_path = _safe_file_in(
        DATA_DIR, f"{series}/{share.set_code}/{share.set_code}_symbol.png"
    )
    return FileResponse(file_path, headers=_NO_STORE)
