#!/usr/bin/env python3
"""One-off backfill: computes card_catalog.image_embedding/image_embedding_fr
for every row missing one (skipping World Championship Deck/reprint sets --
see catalog_refresh/clip_embed.py) but whose corresponding image
(image_path/image_path_fr) already exists on disk (both are relative to
data/, and already include their own "images/" prefix).

Run once via `uv run python scripts/backfill_embeddings.py` from backend/.
New/imported cards get their embedding backfilled automatically by
catalog_refresh/clip_embed.py::reload(), called at the end of the catalog
refresh/image import/metadata import background jobs (see routers/catalog.py)
-- this script only exists to catch up rows scraped before this feature
existed, without waiting for the next refresh/import.
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import SessionLocal  # noqa: E402
from domains.catalog.refresh.clip_embed import reload  # noqa: E402

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

if __name__ == "__main__":
    data_dir = Path("data")
    db = SessionLocal()
    try:
        reload(db, data_dir=data_dir)
    finally:
        db.close()
    logger.info("CLIP embedding backfill done")
