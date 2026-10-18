#!/usr/bin/env python3
"""One-off backfill: links any `_FR`-suffixed image already on disk under
backend/data/images back to its card_catalog row's image_path_fr, for FR
scans that landed there via "Import Images FR" before that import job
started doing this linking itself (see
routers/catalog.py::_link_imported_fr_images(), now also called
automatically at the end of every "fr"-category image import).

Run once via `uv run python scripts/link_fr_images.py` from backend/.
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import SessionLocal  # noqa: E402
from domains.catalog.router import _link_imported_fr_images  # noqa: E402

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

if __name__ == "__main__":
    db = SessionLocal()
    try:
        linked = _link_imported_fr_images(db, Path("data") / "images")
    finally:
        db.close()
    logger.info("Linked %d image_path_fr value(s) from disk", linked)
