import json
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from core.auth import get_current_user, require_auth
from core.database import get_db
from domains.shared import models, schemas

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/purchases", tags=["purchases"], dependencies=[Depends(require_auth)]
)


def _get_owned_purchase_or_404(
    db: Session, purchase_id: int, user_id: int
) -> models.Purchase:
    purchase = db.get(models.Purchase, purchase_id)
    if not purchase or purchase.user_id != user_id:
        raise HTTPException(status_code=404, detail="Purchase not found")
    return purchase


@router.get("", response_model=list[schemas.PurchaseOut])
def list_purchases(
    db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    purchases = (
        db.query(models.Purchase)
        .filter(models.Purchase.user_id == user.id)
        .order_by(models.Purchase.purchased_at.desc(), models.Purchase.id.desc())
        .all()
    )
    return purchases


@router.post("", response_model=schemas.PurchaseOut, status_code=201)
def create_purchase(
    payload: schemas.PurchaseCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    purchase = models.Purchase(
        user_id=user.id,
        product_name=payload.product_name,
        price=payload.price,
        quantity=payload.quantity,
        purchased_at=payload.purchased_at or datetime.now(UTC),
        source=payload.source,
        description=payload.description,
        sets=payload.sets,
    )
    db.add(purchase)
    db.commit()
    db.refresh(purchase)
    return purchase


@router.delete("", response_model=schemas.PurchaseWipeResult)
def delete_all_purchases(
    db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    """Wipe every purchase logged by the current user. Other users' purchase
    logs are untouched."""
    purchase_count = (
        db.query(models.Purchase).filter(models.Purchase.user_id == user.id).count()
    )
    db.query(models.Purchase).filter(models.Purchase.user_id == user.id).delete(
        synchronize_session=False
    )
    db.commit()
    logger.warning(
        "delete-all-purchases: wiped %d purchase(s) for user_id=%d",
        purchase_count,
        user.id,
    )
    return schemas.PurchaseWipeResult(deleted_purchases=purchase_count)


@router.get("/export", response_model=schemas.PurchaseExportAll)
def export_all_purchases(
    response: Response,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    response.headers["Content-Disposition"] = "attachment; filename=purchases.json"
    purchases = (
        db.query(models.Purchase)
        .filter(models.Purchase.user_id == user.id)
        .order_by(models.Purchase.purchased_at.desc(), models.Purchase.id.desc())
        .all()
    )
    return schemas.PurchaseExportAll(
        purchases=[
            schemas.PurchaseExportItem(
                product_name=p.product_name,
                price=p.price,
                quantity=p.quantity,
                purchased_at=p.purchased_at,
                source=p.source,
                description=p.description,
                sets=p.sets or [],
            )
            for p in purchases
        ]
    )


@router.post("/import-all", response_model=list[schemas.PurchaseOut], status_code=201)
def import_all_purchases(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Import a bundle of purchases as produced by Export all purchases.
    All-or-nothing for the whole file: every entry is validated before
    anything is written; if any entry fails, the whole import is rejected
    with an error naming the offending entry and nothing changes."""
    if not file.filename or not file.filename.endswith(".json"):
        logger.warning(
            "purchases import-all rejected: filename=%r is not a .json file",
            file.filename,
        )
        raise HTTPException(status_code=400, detail="Expected a .json file")

    try:
        data = json.load(file.file)
    except json.JSONDecodeError as exc:
        logger.warning(
            "purchases import-all rejected: invalid JSON in %r (%s)",
            file.filename,
            exc,
        )
        raise HTTPException(status_code=400, detail="Invalid JSON file")

    entries = data.get("purchases")
    if not isinstance(entries, list):
        logger.warning(
            "purchases import-all rejected: %r has no 'purchases' list (got %s)",
            file.filename,
            type(entries),
        )
        raise HTTPException(
            status_code=400, detail="Export file has no 'purchases' list"
        )

    logger.info(
        "purchases import-all: starting import of %d purchase(s) from %r",
        len(entries),
        file.filename,
    )

    resolved: list[models.Purchase] = []
    for i, entry in enumerate(entries):
        product_name = entry.get("product_name")
        price = entry.get("price")
        quantity = entry.get("quantity")
        purchased_at = entry.get("purchased_at")
        source = entry.get("source")
        description = entry.get("description")
        sets = entry.get("sets") or []

        if not product_name or not isinstance(product_name, str):
            logger.warning(
                "purchases import-all rejected: entry %d missing product_name: %r",
                i,
                entry,
            )
            raise HTTPException(
                status_code=400,
                detail=f"Purchase entry {i + 1} is missing a product name",
            )
        try:
            price_value = float(price)
        except (TypeError, ValueError):
            price_value = None
        if price_value is None or price_value < 0:
            logger.warning(
                "purchases import-all rejected: entry %d has invalid price %r",
                i,
                price,
            )
            raise HTTPException(
                status_code=400, detail=f"Purchase entry {i + 1} has an invalid price"
            )
        if not isinstance(quantity, int) or quantity < 1:
            logger.warning(
                "purchases import-all rejected: entry %d has invalid quantity %r",
                i,
                quantity,
            )
            raise HTTPException(
                status_code=400,
                detail=f"Purchase entry {i + 1} has an invalid quantity",
            )
        try:
            purchased_at_dt = datetime.fromisoformat(purchased_at)
        except (TypeError, ValueError):
            logger.warning(
                "purchases import-all rejected: entry %d has invalid purchased_at %r",
                i,
                purchased_at,
            )
            raise HTTPException(
                status_code=400,
                detail=f"Purchase entry {i + 1} has an invalid purchased_at",
            )
        if source is not None and not isinstance(source, str):
            raise HTTPException(
                status_code=400, detail=f"Purchase entry {i + 1} has an invalid source"
            )
        if description is not None and not isinstance(description, str):
            raise HTTPException(
                status_code=400,
                detail=f"Purchase entry {i + 1} has an invalid description",
            )
        if not isinstance(sets, list) or not all(isinstance(s, str) for s in sets):
            raise HTTPException(
                status_code=400, detail=f"Purchase entry {i + 1} has invalid sets"
            )

        resolved.append(
            models.Purchase(
                user_id=user.id,
                product_name=product_name,
                price=price,
                quantity=quantity,
                purchased_at=purchased_at_dt,
                source=source,
                description=description,
                sets=sets,
            )
        )

    db.add_all(resolved)
    db.commit()
    for purchase in resolved:
        db.refresh(purchase)

    logger.info(
        "purchases import-all: successfully imported %d purchase(s) from %r",
        len(resolved),
        file.filename,
    )
    return resolved


@router.put("/{purchase_id}", response_model=schemas.PurchaseOut)
def update_purchase(
    purchase_id: int,
    payload: schemas.PurchaseUpdate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    purchase = _get_owned_purchase_or_404(db, purchase_id, user.id)
    purchase.product_name = payload.product_name
    purchase.price = payload.price
    purchase.quantity = payload.quantity
    purchase.purchased_at = payload.purchased_at
    purchase.source = payload.source
    purchase.description = payload.description
    purchase.sets = payload.sets
    db.commit()
    db.refresh(purchase)
    return purchase


@router.delete("/{purchase_id}", status_code=204)
def delete_purchase(
    purchase_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    purchase = _get_owned_purchase_or_404(db, purchase_id, user.id)
    db.delete(purchase)
    db.commit()
