"""Generates the small JPEG variant used for grid tiles/table rows (see
documentation/decisions.md's "Card Thumbnails"). Thumbnails live under
data/thumbnails/, mirroring the relative path of the full-res original under
data/images/ 1:1 -- no DB column tracks them, a thumbnail's location is
always derived from its full-res image_path.
"""

import logging
import time
from collections.abc import Callable
from pathlib import Path

from PIL import Image
from sqlalchemy.orm import Session

from domains.shared import models

logger = logging.getLogger(__name__)

THUMBNAIL_WIDTH = 300
THUMBNAIL_QUALITY = 75
LOG_EVERY = 200


def thumbnail_path_for(
    image_path: Path, images_root: Path, thumbnails_root: Path
) -> Path:
    return thumbnails_root / image_path.relative_to(images_root)


def generate_thumbnail(source_path: Path, dest_path: Path) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source_path) as img:
        img = img.convert("RGB")
        ratio = THUMBNAIL_WIDTH / img.width
        target_size = (THUMBNAIL_WIDTH, max(1, round(img.height * ratio)))
        img = img.resize(target_size, Image.LANCZOS)
        img.save(dest_path, "JPEG", quality=THUMBNAIL_QUALITY)


def generate_thumbnail_if_missing(source_path: Path, dest_path: Path) -> bool:
    """Returns True if a thumbnail was (re)generated."""
    if dest_path.exists():
        return False
    try:
        generate_thumbnail(source_path, dest_path)
        return True
    except Exception:
        logger.exception("Failed to generate thumbnail for %s", source_path)
        return False


def backfill_thumbnails(images_dir: Path, thumbnails_dir: Path) -> tuple[int, int]:
    """Walks every image under images_dir and generates any missing
    thumbnail under thumbnails_dir, mirroring the same relative path.
    Returns (generated, skipped)."""
    source_paths = list(images_dir.rglob("*.jpg"))
    total = len(source_paths)
    logger.info("Thumbnail backfill: found %d image(s) under %s", total, images_dir)

    generated = 0
    skipped = 0
    start = time.monotonic()
    for i, source_path in enumerate(source_paths, start=1):
        dest_path = thumbnail_path_for(source_path, images_dir, thumbnails_dir)
        if generate_thumbnail_if_missing(source_path, dest_path):
            generated += 1
        else:
            skipped += 1
        if i % LOG_EVERY == 0 or i == total:
            logger.info(
                "Thumbnail backfill: processed %d/%d image(s) (%d generated, %d "
                "skipped, %.1fs elapsed)",
                i,
                total,
                generated,
                skipped,
                time.monotonic() - start,
            )
    return generated, skipped


def backfill_catalog_thumbnails(
    db: Session,
    data_dir: Path,
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[int, int]:
    """Generate missing thumbnails for the catalog's standard scans.

    This deliberately runs independently from image_scraper so a thumbnail
    failure cannot interrupt scan downloads.  Variant scans have no grid
    thumbnails, matching the existing display contract.
    """
    paths = {
        path
        for image_path, image_path_fr in db.query(
            models.CardCatalog.image_path, models.CardCatalog.image_path_fr
        )
        for path in (image_path, image_path_fr)
        if path and not path.startswith("__pending__/")
    }
    total = len(paths)
    generated = 0
    skipped = 0
    for index, relative_path in enumerate(sorted(paths), start=1):
        source_path = data_dir / relative_path
        # Standard scans always live in a set's cards/ directory; keeping
        # the derived sibling path here avoids adding a redundant DB column.
        dest_path = source_path.parent.parent / "thumbnails" / source_path.name
        if source_path.is_file() and generate_thumbnail_if_missing(
            source_path, dest_path
        ):
            generated += 1
        else:
            skipped += 1
        if on_progress:
            on_progress(index, total)
    logger.info(
        "Catalog thumbnail backfill: processed %d scan(s), generated %d, skipped %d",
        total,
        generated,
        skipped,
    )
    return generated, skipped
