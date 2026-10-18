import logging
import os

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from core.config import settings
from core.database import get_db
from domains.shared import models

logger = logging.getLogger(__name__)

# Dev (`docker compose up`) has no vps-edge in front of it, so there's no
# X-User-Id header to trust — the app runs unauthenticated locally, same as
# before login existed at all. Prod sets this to "true" (the default) since
# vps-edge's auth_request always populates the header there.
REQUIRE_AUTH = settings.require_auth

# Stand-in identity for dev, where there's no X-User-Id header at all — see
# site/backend/auth.py's identical fallback, which this mirrors.
DEV_USER_ID = int(os.getenv("DEV_USER_ID", "1"))
DEV_USER_EMAIL = os.getenv("DEV_USER_EMAIL", "dev@localhost")
DEV_USER_PSEUDO = os.getenv("DEV_USER_PSEUDO") or None
DEV_USER_LANGUAGE = os.getenv("DEV_USER_LANGUAGE", "fr")


def require_auth(request: Request) -> None:
    """Trust vps-edge's `X-User-Id` header.

    Session verification (JWT, CSRF, login/refresh/logout) now lives entirely
    in the shared `auth-service` — vps-edge's `auth_request` directive calls
    it before ever proxying a request here, so by the time this backend sees
    a request its session is already valid. This just guards against the
    backend being reached some other way (e.g. directly on the Docker
    network, bypassing the edge) — see auth-service/README.md and
    documentation/decisions.md's "Authentication" entry.
    """
    if REQUIRE_AUTH and not request.headers.get("x-user-id"):
        logger.warning(
            "Auth: request to %s missing X-User-Id header (bypassed vps-edge?)",
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials"
        )


def _provision_user(
    db: Session, user_id: int, email: str, pseudo: str | None, language: str | None
) -> models.User:
    """Get-or-create the local shadow row for a session vps-edge already validated.

    `users` stays local purely as the FK target for `combats.player_a_id`/
    `player_b_id` (see documentation/data-model.md's `users` entry) — a user
    id/email this app hasn't seen before is provisioned here on first
    request rather than kept in sync proactively, mirroring
    site/backend/auth.py::_provision_user. `pseudo`/`language` are
    auth-service's canonical fields, refreshed here on every request the
    same way `email` is — this app doesn't let users edit them locally.
    """
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user is not None:
        if user.email != email or user.pseudo != pseudo or user.language != language:
            user.email = email
            user.pseudo = pseudo
            user.language = language
            db.commit()
            db.refresh(user)
        return user
    user = models.User(id=user_id, email=email, pseudo=pseudo, language=language)
    db.add(user)
    db.commit()
    db.refresh(user)
    logger.info("Auth: provisioned new local user_id=%d (%s)", user_id, email)
    return user


def get_current_user(request: Request, db: Session = Depends(get_db)) -> models.User:
    """The logged-in user, provisioned locally on first sight. Used by
    routers that need to know *who* is making the request (e.g. the Combat
    Log), unlike `require_auth` above which only checks a session exists."""
    if not REQUIRE_AUTH:
        return _provision_user(
            db, DEV_USER_ID, DEV_USER_EMAIL, DEV_USER_PSEUDO, DEV_USER_LANGUAGE
        )

    user_id = request.headers.get("x-user-id")
    email = request.headers.get("x-user-email")
    pseudo = request.headers.get("x-user-pseudo") or None
    language = request.headers.get("x-user-language") or None
    if not user_id or not email:
        logger.warning(
            "Auth: request to %s missing X-User-Id/X-User-Email header",
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials"
        )
    return _provision_user(db, int(user_id), email, pseudo, language)


def require_admin(
    current_user: models.User = Depends(get_current_user),
) -> models.User:
    """Gate for the Gestion page's Catalog section (shared/global data, unlike
    the per-user Collection/Decks/Combats/Purchases sections). `is_admin` is
    local-only — auth-service has no concept of it — set directly in this
    app's `users` table (see documentation/data-model.md)."""
    if not current_user.is_admin:
        logger.warning("Auth: user_id=%d denied admin access", current_user.id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required"
        )
    return current_user
