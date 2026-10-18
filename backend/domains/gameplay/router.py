import json
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session, joinedload

from core.auth import require_auth
from core.database import get_db
from domains.shared import models, schemas

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/combats", tags=["combats"], dependencies=[Depends(require_auth)]
)


def _get_deck_or_404(db: Session, deck_id: int) -> models.Deck:
    deck = db.query(models.Deck).filter(models.Deck.id == deck_id).first()
    if not deck:
        raise HTTPException(status_code=404, detail="Deck not found")
    return deck


def _resolve_deck_by_name(
    db: Session, name: str, owner_email: str | None
) -> models.Deck | None:
    """Deck names are only unique per-owner (see decisions.md's "Multi-user
    Data Ownership"), so match on (name, owner_email) when the export carries
    an owner email. Falls back to name-only matching for older export files
    (or decks that predate the per-user backfill) that don't have one --
    ambiguous only if two different users happen to share both a deck name
    and an un-backfilled export."""
    query = db.query(models.Deck).filter(models.Deck.name == name)
    if owner_email:
        query = query.join(models.User, models.Deck.user_id == models.User.id).filter(
            models.User.email == owner_email
        )
    return query.first()


def _get_user_or_404(db: Session, user_id: int) -> models.User:
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


def _snapshot_deck(db: Session, deck_id: int) -> list[dict]:
    """Freeze a deck's current card list (names/quantities) so a combat keeps
    representing what the deck actually looked like when it was logged, even
    if the deck is edited afterward."""
    deck_cards = (
        db.query(models.DeckCard)
        .filter(models.DeckCard.deck_id == deck_id)
        .options(joinedload(models.DeckCard.card).joinedload(models.Card.catalog_card))
        .all()
    )
    return [
        schemas.CombatSnapshotCard(
            card_id=dc.card.id,
            variant_type=dc.variant_type,
            quantity_in_deck=dc.quantity_in_deck,
            name=dc.card.catalog_card.name,
            set_name=dc.card.catalog_card.set_name,
            image_path=dc.card.catalog_card.image_path,
            supertype=dc.card.catalog_card.supertype,
        ).model_dump()
        for dc in deck_cards
    ]


def _to_combat_out(combat: models.Combat) -> schemas.CombatOut:
    return schemas.CombatOut(
        id=combat.id,
        deck_a_id=combat.deck_a_id,
        deck_a_name=(
            combat.deck_a.name if combat.deck_a else combat.deck_a_name_snapshot
        ),
        player_a_id=combat.player_a_id,
        player_a_email=combat.player_a.email,
        player_a_pseudo=combat.player_a.pseudo,
        deck_b_id=combat.deck_b_id,
        deck_b_name=(
            combat.deck_b.name if combat.deck_b else combat.deck_b_name_snapshot
        ),
        player_b_id=combat.player_b_id,
        player_b_email=combat.player_b.email,
        player_b_pseudo=combat.player_b.pseudo,
        winner=combat.winner,
        loser_score=combat.loser_score,
        played_at=combat.played_at,
        created_at=combat.created_at,
        deck_a_snapshot=combat.deck_a_snapshot,
        deck_b_snapshot=combat.deck_b_snapshot,
    )


@router.get("", response_model=list[schemas.CombatOut])
def list_combats(db: Session = Depends(get_db)):
    combats = (
        db.query(models.Combat)
        .order_by(models.Combat.played_at.desc(), models.Combat.id.desc())
        .all()
    )
    return [_to_combat_out(c) for c in combats]


@router.post("", response_model=schemas.CombatOut, status_code=201)
def create_combat(payload: schemas.CombatCreate, db: Session = Depends(get_db)):
    deck_a = _get_deck_or_404(db, payload.deck_a_id)
    deck_b = _get_deck_or_404(db, payload.deck_b_id)
    if deck_a.deck_type == "phantom" or deck_b.deck_type == "phantom":
        raise HTTPException(
            status_code=400, detail="Phantom decks can't be used to log a combat"
        )
    _get_user_or_404(db, payload.player_a_id)
    _get_user_or_404(db, payload.player_b_id)

    combat = models.Combat(
        deck_a_id=payload.deck_a_id,
        player_a_id=payload.player_a_id,
        deck_b_id=payload.deck_b_id,
        player_b_id=payload.player_b_id,
        winner=payload.winner,
        loser_score=payload.loser_score,
        played_at=payload.played_at or datetime.now(UTC),
        deck_a_snapshot=_snapshot_deck(db, payload.deck_a_id),
        deck_b_snapshot=_snapshot_deck(db, payload.deck_b_id),
        deck_a_name_snapshot=deck_a.name,
        deck_b_name_snapshot=deck_b.name,
    )
    db.add(combat)
    db.commit()
    db.refresh(combat)
    return _to_combat_out(combat)


@router.delete("", response_model=schemas.CombatWipeResult)
def delete_all_combats(db: Session = Depends(get_db)):
    """Wipe every combat log entry. Doesn't touch decks, cards, or the
    collection — combats are a results log only, not linked to deck-building."""
    combat_count = db.query(models.Combat).count()
    db.query(models.Combat).delete(synchronize_session=False)
    db.commit()
    logger.warning("delete-all-combats: wiped %d combat(s)", combat_count)
    return schemas.CombatWipeResult(deleted_combats=combat_count)


@router.get("/export", response_model=schemas.CombatExportAll)
def export_all_combats(response: Response, db: Session = Depends(get_db)):
    response.headers["Content-Disposition"] = "attachment; filename=combats.json"
    combats = (
        db.query(models.Combat)
        .order_by(models.Combat.played_at.desc(), models.Combat.id.desc())
        .all()
    )
    return schemas.CombatExportAll(
        combats=[
            schemas.CombatExportItem(
                deck_a_name=c.deck_a.name if c.deck_a else c.deck_a_name_snapshot,
                deck_a_owner_email=(
                    c.deck_a.owner.email if c.deck_a and c.deck_a.owner else None
                ),
                player_a_email=c.player_a.email,
                player_a_pseudo=c.player_a.pseudo,
                deck_b_name=c.deck_b.name if c.deck_b else c.deck_b_name_snapshot,
                deck_b_owner_email=(
                    c.deck_b.owner.email if c.deck_b and c.deck_b.owner else None
                ),
                player_b_email=c.player_b.email,
                player_b_pseudo=c.player_b.pseudo,
                winner=c.winner,
                loser_score=c.loser_score,
                played_at=c.played_at,
                deck_a_snapshot=c.deck_a_snapshot,
                deck_b_snapshot=c.deck_b_snapshot,
            )
            for c in combats
        ]
    )


@router.post("/import-all", response_model=list[schemas.CombatOut], status_code=201)
def import_all_combats(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Import a bundle of combats as produced by Export all combats. Decks and
    players are matched by name/email (not raw id, which won't line up across
    environments/imports). A side whose deck can't be resolved (e.g. it was
    since deleted) still imports as long as the entry carries its own
    deck_a_snapshot/deck_b_snapshot -- that side's deck_a_id/deck_b_id is left
    NULL and its name is taken from the entry's own deck_a_name/deck_b_name,
    same as a live deck deleted after being referenced by a combat (see
    combats.deck_a_id in data-model.md). All-or-nothing for the whole file
    otherwise: every entry is validated before anything is written; if any
    entry fails, the whole import is rejected with an error naming the
    offending entry and nothing changes."""
    if not file.filename or not file.filename.endswith(".json"):
        logger.warning(
            "combats import-all rejected: filename=%r is not a .json file",
            file.filename,
        )
        raise HTTPException(status_code=400, detail="Expected a .json file")

    try:
        data = json.load(file.file)
    except json.JSONDecodeError as exc:
        logger.warning(
            "combats import-all rejected: invalid JSON in %r (%s)",
            file.filename,
            exc,
        )
        raise HTTPException(status_code=400, detail="Invalid JSON file")

    entries = data.get("combats")
    if not isinstance(entries, list):
        logger.warning(
            "combats import-all rejected: %r has no 'combats' list (got %s)",
            file.filename,
            type(entries),
        )
        raise HTTPException(status_code=400, detail="Export file has no 'combats' list")

    logger.info(
        "combats import-all: starting import of %d combat(s) from %r",
        len(entries),
        file.filename,
    )

    resolved: list[models.Combat] = []
    for i, entry in enumerate(entries):
        deck_a_name = entry.get("deck_a_name")
        deck_a_owner_email = entry.get("deck_a_owner_email")
        player_a_email = entry.get("player_a_email")
        deck_b_name = entry.get("deck_b_name")
        deck_b_owner_email = entry.get("deck_b_owner_email")
        player_b_email = entry.get("player_b_email")
        winner = entry.get("winner")
        loser_score = entry.get("loser_score")
        played_at = entry.get("played_at")

        if (
            not deck_a_name
            or not player_a_email
            or not deck_b_name
            or not player_b_email
        ):
            logger.warning(
                "combats import-all rejected: entry %d missing deck/player fields: %r",
                i,
                entry,
            )
            raise HTTPException(
                status_code=400,
                detail=f"Combat entry {i + 1} is missing a deck or player",
            )
        if winner not in ("a", "b"):
            logger.warning(
                "combats import-all rejected: entry %d has invalid winner %r", i, winner
            )
            raise HTTPException(
                status_code=400, detail=f"Combat entry {i + 1} has an invalid winner"
            )
        if not isinstance(loser_score, int) or loser_score < 1 or loser_score > 6:
            logger.warning(
                "combats import-all rejected: entry %d has invalid loser_score %r",
                i,
                loser_score,
            )
            raise HTTPException(
                status_code=400,
                detail=f"Combat entry {i + 1} has an invalid loser_score",
            )
        try:
            played_at_dt = datetime.fromisoformat(played_at)
        except (TypeError, ValueError):
            logger.warning(
                "combats import-all rejected: entry %d has invalid played_at %r",
                i,
                played_at,
            )
            raise HTTPException(
                status_code=400, detail=f"Combat entry {i + 1} has an invalid played_at"
            )

        deck_a = _resolve_deck_by_name(db, deck_a_name, deck_a_owner_email)
        deck_a_snapshot = entry.get("deck_a_snapshot")
        if not deck_a and not isinstance(deck_a_snapshot, list):
            logger.warning(
                "combats import-all rejected: entry %d references unknown deck %r "
                "with no snapshot to fall back on",
                i,
                deck_a_name,
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    f'Combat entry {i + 1}: unknown deck "{deck_a_name}" and no '
                    "deck_a_snapshot to import it as a historical record"
                ),
            )
        deck_b = _resolve_deck_by_name(db, deck_b_name, deck_b_owner_email)
        deck_b_snapshot = entry.get("deck_b_snapshot")
        if not deck_b and not isinstance(deck_b_snapshot, list):
            logger.warning(
                "combats import-all rejected: entry %d references unknown deck %r "
                "with no snapshot to fall back on",
                i,
                deck_b_name,
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    f'Combat entry {i + 1}: unknown deck "{deck_b_name}" and no '
                    "deck_b_snapshot to import it as a historical record"
                ),
            )
        player_a = (
            db.query(models.User).filter(models.User.email == player_a_email).first()
        )
        if not player_a:
            logger.warning(
                "combats import-all rejected: entry %d references unknown player %r",
                i,
                player_a_email,
            )
            raise HTTPException(
                status_code=400,
                detail=f'Combat entry {i + 1}: unknown player "{player_a_email}"',
            )
        player_b = (
            db.query(models.User).filter(models.User.email == player_b_email).first()
        )
        if not player_b:
            logger.warning(
                "combats import-all rejected: entry %d references unknown player %r",
                i,
                player_b_email,
            )
            raise HTTPException(
                status_code=400,
                detail=f'Combat entry {i + 1}: unknown player "{player_b_email}"',
            )

        if not isinstance(deck_a_snapshot, list):
            deck_a_snapshot = _snapshot_deck(db, deck_a.id)
        if not isinstance(deck_b_snapshot, list):
            deck_b_snapshot = _snapshot_deck(db, deck_b.id)

        resolved.append(
            models.Combat(
                deck_a_id=deck_a.id if deck_a else None,
                player_a_id=player_a.id,
                deck_b_id=deck_b.id if deck_b else None,
                player_b_id=player_b.id,
                winner=winner,
                loser_score=loser_score,
                played_at=played_at_dt,
                deck_a_snapshot=deck_a_snapshot,
                deck_b_snapshot=deck_b_snapshot,
                deck_a_name_snapshot=deck_a.name if deck_a else deck_a_name,
                deck_b_name_snapshot=deck_b.name if deck_b else deck_b_name,
            )
        )

    db.add_all(resolved)
    db.commit()
    for combat in resolved:
        db.refresh(combat)

    logger.info(
        "combats import-all: successfully imported %d combat(s) from %r",
        len(resolved),
        file.filename,
    )
    return [_to_combat_out(c) for c in resolved]


def _get_combat_or_404(db: Session, combat_id: int) -> models.Combat:
    combat = db.query(models.Combat).filter(models.Combat.id == combat_id).first()
    if not combat:
        raise HTTPException(status_code=404, detail="Combat not found")
    return combat


@router.put("/{combat_id}", response_model=schemas.CombatOut)
def update_combat(
    combat_id: int, payload: schemas.CombatUpdate, db: Session = Depends(get_db)
):
    combat = _get_combat_or_404(db, combat_id)
    deck_a = _get_deck_or_404(db, payload.deck_a_id)
    deck_b = _get_deck_or_404(db, payload.deck_b_id)
    _get_user_or_404(db, payload.player_a_id)
    _get_user_or_404(db, payload.player_b_id)

    if payload.deck_a_id != combat.deck_a_id:
        combat.deck_a_snapshot = _snapshot_deck(db, payload.deck_a_id)
        combat.deck_a_name_snapshot = deck_a.name
    if payload.deck_b_id != combat.deck_b_id:
        combat.deck_b_snapshot = _snapshot_deck(db, payload.deck_b_id)
        combat.deck_b_name_snapshot = deck_b.name

    combat.deck_a_id = payload.deck_a_id
    combat.player_a_id = payload.player_a_id
    combat.deck_b_id = payload.deck_b_id
    combat.player_b_id = payload.player_b_id
    combat.winner = payload.winner
    combat.loser_score = payload.loser_score
    combat.played_at = payload.played_at

    db.commit()
    db.refresh(combat)
    return _to_combat_out(combat)


@router.delete("/{combat_id}", status_code=204)
def delete_combat(combat_id: int, db: Session = Depends(get_db)):
    combat = _get_combat_or_404(db, combat_id)
    db.delete(combat)
    db.commit()
