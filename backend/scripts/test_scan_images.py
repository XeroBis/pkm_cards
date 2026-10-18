#!/usr/bin/env python3
"""Ad-hoc test harness: runs the live CLIP matching pipeline
(catalog_refresh/clip_embed.py -- see documentation/decisions.md's "Card
Scan Recognition") against a folder of real photos, so a recognition
result can be checked/reproduced against actual camera captures instead of
only the synthetic images tests/test_clip_embed.py generates in code.

Unlike POST /api/scan/identify, this does NOT crop to a guide box -- these
are whole saved photos, not a live camera frame with a known on-screen box
-- so results depend on how tightly each photo is already cropped to the
card. By default tries both the EN and FR index for every image (a mixed
folder, e.g. an English reference scan next to a French phone photo, is
exactly what scratch_scan_test/ has) and reports whichever matched, or both
if both did; pass --language to restrict to one.

Run via:
  docker compose exec backend uv run python scripts/test_scan_images.py [folder] [--language en|fr]

Defaults to backend/scratch_scan_test/ if no folder is given.
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import SessionLocal  # noqa: E402
from domains.catalog.refresh import clip_embed  # noqa: E402
from domains.shared import models  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(message)s")
logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
DEFAULT_FOLDER = Path(__file__).resolve().parent.parent / "scratch_scan_test"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder",
        type=Path,
        nargs="?",
        default=DEFAULT_FOLDER,
        help=f"Folder of test photos (.jpg/.jpeg/.png), default: {DEFAULT_FOLDER}",
    )
    parser.add_argument(
        "--language",
        choices=["en", "fr"],
        default=None,
        help="Restrict matching to one language index (default: try both)",
    )
    args = parser.parse_args()

    if not args.folder.is_dir():
        print(f"No such folder: {args.folder}")
        return

    images = sorted(
        p for p in args.folder.iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS
    )
    if not images:
        print(f"No images found in {args.folder}")
        return

    languages = [args.language] if args.language else ["en", "fr"]

    db = SessionLocal()
    try:
        # No data_dir -- list-only, same as main.py's startup: loads
        # whatever's already computed, doesn't backfill.
        clip_embed.reload(db)
        for lang in languages:
            print(
                f"Loaded {clip_embed.embedding_count(lang)} {lang.upper()} catalog embedding(s)"
            )
        print()

        matched_count = 0
        for path in images:
            print("=" * 70)
            print(path.name)

            embedding = clip_embed.compute_embedding(path)
            if embedding is None:
                print("RESULT: could not read/embed this file")
                continue

            best = None  # (language, catalog_id, similarity)
            for lang in languages:
                match = clip_embed.find_closest_match(embedding, lang)
                if match is not None:
                    catalog_id, similarity = match
                    print(
                        f"  {lang.upper()}: matched catalog_id={catalog_id} at similarity={similarity:.4f}"
                    )
                    if best is None or similarity > best[2]:
                        best = (lang, catalog_id, similarity)
                else:
                    print(f"  {lang.upper()}: no match")

            if best is None:
                print("RESULT: NO MATCH")
            else:
                lang, catalog_id, similarity = best
                card = db.get(models.CardCatalog, catalog_id)
                matched_count += 1
                print(
                    f"RESULT: {card.name!r} ({card.set_name}, {card.set_code} "
                    f"#{card.card_number}) via {lang.upper()}, similarity={similarity:.4f}"
                )

        print("=" * 70)
        print(f"Matched {matched_count}/{len(images)} image(s)")
    finally:
        db.close()


if __name__ == "__main__":
    main()
