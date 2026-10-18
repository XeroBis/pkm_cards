#!/usr/bin/env python3
"""One-off: prints every locally-known user (id, email, pseudo) so an
operator can pick which id to backfill existing cards/decks/collection_history
onto after the multi-user migration (see scripts/assign_owner.py and
documentation/decisions.md's "Multi-user Data Ownership").

Run via `docker compose exec backend uv run python scripts/list_users.py`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import SessionLocal  # noqa: E402
from domains.shared import models  # noqa: E402

if __name__ == "__main__":
    db = SessionLocal()
    try:
        users = db.query(models.User).order_by(models.User.id).all()
        if not users:
            print("No users found.")
        for user in users:
            print(f"id={user.id}\temail={user.email}\tpseudo={user.pseudo or ''}")
    finally:
        db.close()
