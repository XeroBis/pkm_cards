#!/usr/bin/env python3
"""One-off: backfills every cards/decks/collection_history row that still has
no owner (user_id IS NULL) onto the given user id. Run once per environment
after the multi-user migration adds the nullable user_id column, before the
follow-up migration locks it to NOT NULL - see scripts/list_users.py and
documentation/decisions.md's "Multi-user Data Ownership".

Run via `docker compose exec backend uv run python scripts/assign_owner.py <user_id>`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import SessionLocal  # noqa: E402
from domains.shared import models  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        print("Usage: uv run python scripts/assign_owner.py <user_id>")
        sys.exit(1)
    user_id = int(sys.argv[1])

    db = SessionLocal()
    try:
        user = db.get(models.User, user_id)
        if not user:
            print(f"No user with id={user_id} - run scripts/list_users.py first.")
            sys.exit(1)

        cards_updated = (
            db.query(models.Card)
            .filter(models.Card.user_id.is_(None))
            .update({"user_id": user_id}, synchronize_session=False)
        )
        decks_updated = (
            db.query(models.Deck)
            .filter(models.Deck.user_id.is_(None))
            .update({"user_id": user_id}, synchronize_session=False)
        )
        history_updated = (
            db.query(models.CollectionHistory)
            .filter(models.CollectionHistory.user_id.is_(None))
            .update({"user_id": user_id}, synchronize_session=False)
        )
        db.commit()
        print(
            f"Assigned owner user_id={user_id} ({user.email}) to "
            f"{cards_updated} card(s), {decks_updated} deck(s), "
            f"{history_updated} collection history row(s)."
        )
    finally:
        db.close()
