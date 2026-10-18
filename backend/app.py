import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from core.config import settings
from core.database import SessionLocal
from domains.catalog import router as catalog
from domains.catalog.refresh import clip_embed
from domains.collection import router as cards
from domains.decks import convert_router as convert
from domains.decks import exports as draft_export
from domains.decks import router as decks
from domains.decks import upgrades as deck_upgrade_drafts
from domains.gameplay import router as combats
from domains.scanning import router as scan
from domains.sharing import router as shares
from domains.shopping import purchases
from domains.shopping import router as shopping_lists
from domains.users import router as users

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)

# Schema is managed by Alembic migrations (run via `alembic upgrade head`
# before the app starts, see Dockerfile / docker-compose.prod.yml) rather
# than created here.

_startup_db = SessionLocal()
try:
    # Loads the in-memory CLIP embedding matrices used by the Card Scan
    # feature's image-similarity match -- see catalog_refresh/clip_embed.py.
    # No data_dir here deliberately: backfilling missing embeddings involves
    # a file-existence check (and possibly a CLIP forward pass) per
    # card_catalog row, too heavy to re-run on every dev `--reload` (this
    # module-level block re-executes on every watched-file save, unlike an
    # `@app.on_event("startup")` handler); backfilling instead happens via
    # the "update_embeddings" refresh step and image/metadata import jobs
    # (see routers/catalog.py) or scripts/backfill_embeddings.py.
    clip_embed.reload(_startup_db)
finally:
    _startup_db.close()

app = FastAPI(title="Pokemon Card Collection Tracker")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(catalog.router)
app.include_router(catalog.public_router)
app.include_router(cards.router)
app.include_router(decks.router)
app.include_router(deck_upgrade_drafts.router)
app.include_router(draft_export.router)
app.include_router(combats.router)
app.include_router(purchases.router)
app.include_router(users.router)
app.include_router(convert.router)
app.include_router(scan.router)
app.include_router(shares.router)
app.include_router(shares.public_router)
app.include_router(shopping_lists.router)


class CachedStaticFiles(StaticFiles):
    """Card images are scraped once and never change in place, so it's safe
    for browsers to cache them indefinitely instead of revalidating on every
    request (see documentation/decisions.md's "Card Images")."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


# Every downloaded asset (card scans, thumbnails, set logos/symbols) now
# lives nested under data/<series>/<set_code>/ (see
# catalog_refresh/html_import.py), and every path the DB/API hands back
# (card_catalog.image_path/image_path_fr, card_catalog_variants' paths, the
# logo/symbol paths GET /api/catalog/sets computes) is already relative to
# this one root -- a single mount serves all of it, replacing the old
# per-category (images/thumbnails/set_logos/set_symbols/variant_images)
# mounts.
data_dir = Path(__file__).parent / "data"
data_dir.mkdir(parents=True, exist_ok=True)
app.mount("/card-images", CachedStaticFiles(directory=data_dir), name="card-images")
