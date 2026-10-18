"""CLIP image-embedding matching, used by the Card Scan feature (see
routers/scan.py and documentation/decisions.md's "Card Scan Recognition")
as the sole card-recognition method. Replaces the earlier perceptual-hash
approach (catalog_refresh/phash.py, removed).

Unlike thumbnails (catalog_refresh/thumbnails.py, purely file-derived), an
embedding is stored in card_catalog.image_embedding/image_embedding_fr (see
models.py) since a nearest-neighbor search needs every embedding available
without re-reading and re-embedding ~20,400 images on every scan request.
The in-memory matrices below are rebuilt by reload() the same way
catalog_refresh/translations.py's merged lists are -- at startup and
unconditionally at the end of any job that can leave rows without an
embedding (a catalog refresh/metadata import adding rows before their image
exists on disk yet, or an image import landing files for rows that already
existed without one).

Two separate indexes -- English (image_embedding) and French
(image_embedding_fr) -- are kept, not merged, since the Card Scan UI has the
user pick a scan language up front and only that language's index is
searched (see routers/scan.py and documentation/features.md's "Card Scan").

World Championship Deck (WDC/"WC") sets (card_catalog.series ==
"World Championships") are reprints of another card, not a distinct print,
and are never embedded -- see backfill_missing_embeddings() below and
documentation/decisions.md's "Card Scan Recognition".
"""

import logging
from pathlib import Path

import numpy as np
from PIL import Image
from sqlalchemy import or_
from sqlalchemy.orm import Session

from domains.catalog.refresh.clip_model import load_model
from domains.shared import models

logger = logging.getLogger(__name__)

# Cosine similarity (embeddings are L2-normalized, so this is a plain dot
# product) above which a match is accepted -- picked empirically against
# CLIP's typical same-image/different-card similarity spread, not derived
# from a formula.
MATCH_SIMILARITY_THRESHOLD = 0.90

# Lower bar used only for the "no confident match" candidate list (see
# find_top_candidates/routers/scan.py) -- below MATCH_SIMILARITY_THRESHOLD
# so it never fires for an already-confident match, but high enough to
# still filter out a frame that isn't close to *anything* in the catalog
# (e.g. a blank/blurry capture), rather than always surfacing some N
# nearest neighbors regardless of how unrelated they are.
CANDIDATE_SIMILARITY_THRESHOLD = 0.75

# How many candidates the "no confident match" picker shows -- see
# find_top_candidates/documentation/decisions.md's "Card Scan Recognition".
CANDIDATE_COUNT = 5

WC_SERIES = "World Championships"

# One in-memory (catalog_ids, matrix) pair per language -- matrix is
# (n, embedding_dim) float32, rows L2-normalized, so a match is a single
# vectorized dot product against a query vector.
_INDEX: dict[str, tuple[list[int], np.ndarray]] = {
    "en": ([], np.zeros((0, 0), dtype=np.float32)),
    "fr": ([], np.zeros((0, 0), dtype=np.float32)),
}


def compute_embedding(image_path: Path) -> list[float] | None:
    try:
        model, preprocess, device = load_model()
        with Image.open(image_path) as img:
            image = img.convert("RGB")
            return compute_embedding_from_image(image)
    except Exception:
        logger.exception("Failed to compute CLIP embedding for %s", image_path)
        return None


def compute_embedding_from_image(image: Image.Image) -> list[float] | None:
    """Same as compute_embedding(), but for an already-open image (a camera
    frame) rather than a file on disk -- used by routers/scan.py, which
    never writes the uploaded frame to disk. A single image, not a batch:
    a live scan request only ever has one frame to embed, unlike
    backfill_missing_embeddings() below, which batches many at once."""
    try:
        import torch

        model, preprocess, device = load_model()
        tensor = preprocess(image).unsqueeze(0).to(device)
        with torch.no_grad():
            features = model.encode_image(tensor)
            features = features / features.norm(dim=-1, keepdim=True)
        return features.cpu().numpy()[0].tolist()
    except Exception:
        logger.exception("Failed to compute CLIP embedding for uploaded frame")
        return None


# How many images go through one model.encode_image() forward pass during a
# bulk backfill. A CLIP forward pass has a fixed per-call cost that a
# one-image-at-a-time loop (compute_embedding(), called once per image) pays
# separately every time; batching amortizes it across every image in the
# batch instead. Benchmarked ~170ms/image one-at-a-time vs. ~55-60ms/image
# batched (a ~3x throughput gain) on this app's dev hardware (CPU
# inference, 8 torch threads -- more threads measured *slower* here, likely
# thread-contention overhead, so left at torch's default rather than forced
# up); batches larger than 32 measured no further improvement. See
# decisions.md's "Card Scan Recognition". Also doubles as the commit
# cadence, so progress survives a mid-run restart (dev's hot-reload-heavy
# environment in particular) without needing a separate constant.
BATCH_SIZE = 32


def compute_embeddings_batch(image_paths: list[Path]) -> list[list[float] | None]:
    """Computes CLIP embeddings for several images in one batched forward
    pass -- see BATCH_SIZE above for why this is dramatically faster per-
    image than calling compute_embedding() once per image. A single
    corrupt/unreadable image doesn't fail the whole batch: it's dropped
    before the forward pass runs, and its slot in the returned list (same
    length/order as image_paths) is None."""
    import torch

    model, preprocess, device = load_model()
    tensors = []
    valid_indices = []
    for i, path in enumerate(image_paths):
        try:
            with Image.open(path) as img:
                tensors.append(preprocess(img.convert("RGB")))
            valid_indices.append(i)
        except Exception:
            logger.exception("Failed to load image for CLIP batch: %s", path)

    results: list[list[float] | None] = [None] * len(image_paths)
    if not tensors:
        return results
    batch = torch.stack(tensors).to(device)
    with torch.no_grad():
        features = model.encode_image(batch)
        features = features / features.norm(dim=-1, keepdim=True)
    for idx, vector in zip(valid_indices, features.cpu().numpy(), strict=True):
        results[idx] = vector.tolist()
    return results


def backfill_missing_embeddings(db: Session, data_dir: Path, on_progress=None) -> int:
    """Computes image_embedding/image_embedding_fr for every card_catalog
    row missing one but whose corresponding image (image_path/
    image_path_fr) already exists on disk -- skipping any row whose
    series is "World Championships" (WC/reprint sets are never embedded,
    see this module's docstring). `data_dir` is the `backend/data/` root --
    image_path/image_path_fr already include their own "images/" prefix
    (e.g. "images/151_MEW_MEW/Charizard_MEW_6.jpg"), so this must NOT be
    joined under a data/images/ directory (that would double the
    "images/" segment).

    Flattens every still-needed embedding (a row can need up to two -- EN
    and FR) into one worklist and runs it through compute_embeddings_batch()
    BATCH_SIZE at a time, rather than one image per model call -- see that
    constant's docstring. `on_progress(done, total)`, if given, is called
    after every batch; done/total now count individual embeddings, not
    rows (a row needing both languages contributes two). Returns the
    number of embeddings computed."""
    rows = (
        db.query(models.CardCatalog)
        # NULL-safe "not a WC set": a plain `series != WC_SERIES` excludes
        # every row where series is NULL too (SQL's `NULL != x` is unknown,
        # not true), silently skipping every card with no series recorded
        # at all -- 126 real rows in this app's catalog, none of them WC.
        .filter(
            or_(
                models.CardCatalog.series != WC_SERIES,
                models.CardCatalog.series.is_(None),
            )
        )
        .filter(
            models.CardCatalog.image_embedding.is_(None)
            | (
                models.CardCatalog.image_path_fr.isnot(None)
                & models.CardCatalog.image_embedding_fr.is_(None)
            )
        )
        .all()
    )
    work: list[tuple[models.CardCatalog, str, Path]] = []
    for row in rows:
        if row.image_embedding is None:
            source_path = data_dir / row.image_path
            if source_path.exists():
                work.append((row, "image_embedding", source_path))
        if row.image_path_fr is not None and row.image_embedding_fr is None:
            source_path_fr = data_dir / row.image_path_fr
            if source_path_fr.exists():
                work.append((row, "image_embedding_fr", source_path_fr))

    total = len(work)
    if on_progress:
        on_progress(0, total)
    updated = 0
    for batch_start in range(0, total, BATCH_SIZE):
        batch = work[batch_start : batch_start + BATCH_SIZE]
        embeddings = compute_embeddings_batch([item[2] for item in batch])
        for (row, column, _path), embedding in zip(batch, embeddings, strict=True):
            if embedding is not None:
                setattr(row, column, embedding)
                updated += 1
        db.commit()
        done = min(batch_start + BATCH_SIZE, total)
        if on_progress:
            on_progress(done, total)
    if updated:
        logger.info("Card Scan: computed %d new CLIP embedding(s)", updated)
    return updated


def reload(db: Session, data_dir: Path | None = None, on_progress=None) -> None:
    """Backfills any embedding still missing (when data_dir -- the
    backend/data/ root -- is given) then rebuilds the in-memory EN/FR
    matrices the Card Scan endpoint compares against -- call at startup and
    after any job that can add card_catalog rows or new images (catalog
    refresh, image import, metadata import), the same call sites as
    catalog_refresh/translations.py::reload()."""
    global _INDEX
    if data_dir is not None:
        backfill_missing_embeddings(db, data_dir, on_progress=on_progress)
    rows = (
        db.query(
            models.CardCatalog.id,
            models.CardCatalog.image_embedding,
            models.CardCatalog.image_embedding_fr,
        )
        .filter(
            models.CardCatalog.image_embedding.isnot(None)
            | models.CardCatalog.image_embedding_fr.isnot(None)
        )
        .all()
    )
    en_ids: list[int] = []
    en_vecs: list[list[float]] = []
    fr_ids: list[int] = []
    fr_vecs: list[list[float]] = []
    for catalog_id, embedding, embedding_fr in rows:
        if embedding is not None:
            en_ids.append(catalog_id)
            en_vecs.append(embedding)
        if embedding_fr is not None:
            fr_ids.append(catalog_id)
            fr_vecs.append(embedding_fr)
    _INDEX = {
        "en": (
            en_ids,
            (
                np.array(en_vecs, dtype=np.float32)
                if en_vecs
                else np.zeros((0, 0), dtype=np.float32)
            ),
        ),
        "fr": (
            fr_ids,
            (
                np.array(fr_vecs, dtype=np.float32)
                if fr_vecs
                else np.zeros((0, 0), dtype=np.float32)
            ),
        ),
    }


def embedding_count(language: str) -> int:
    """Number of catalog embeddings currently loaded in memory for a
    language ('en'/'fr') -- used by routers/scan.py's diagnostic logging to
    tell "no embeddings loaded yet" (reload() never ran / catalog has no
    embeddings for that language) apart from "loaded, but nothing close
    enough matched"."""
    ids, _ = _INDEX.get(language, ([], None))
    return len(ids)


def find_closest_match(
    embedding: list[float], language: str
) -> tuple[int, float] | None:
    """Returns (catalog_id, similarity) for the closest embedding above
    MATCH_SIMILARITY_THRESHOLD within the given language's index ('en' or
    'fr'), or None if nothing is close enough / that language has no
    embeddings loaded."""
    ids, matrix = _INDEX.get(language, ([], None))
    if matrix is None or matrix.shape[0] == 0:
        return None
    query = np.asarray(embedding, dtype=np.float32)
    similarities = matrix @ query
    best_idx = int(np.argmax(similarities))
    best_similarity = float(similarities[best_idx])
    if best_similarity < MATCH_SIMILARITY_THRESHOLD:
        return None
    return ids[best_idx], best_similarity


def find_top_candidates(
    embedding: list[float], language: str
) -> list[tuple[int, float]]:
    """Returns up to CANDIDATE_COUNT (catalog_id, similarity) pairs, most
    similar first, for embeddings at or above CANDIDATE_SIMILARITY_THRESHOLD
    within the given language's index -- used by routers/scan.py to offer a
    manual pick when find_closest_match() found nothing confident enough on
    its own. Empty if that language has no embeddings loaded or nothing
    clears the (lower) candidate bar."""
    ids, matrix = _INDEX.get(language, ([], None))
    if matrix is None or matrix.shape[0] == 0:
        return []
    query = np.asarray(embedding, dtype=np.float32)
    similarities = matrix @ query
    order = np.argsort(similarities)[::-1][:CANDIDATE_COUNT]
    return [
        (ids[idx], float(similarities[idx]))
        for idx in order
        if similarities[idx] >= CANDIDATE_SIMILARITY_THRESHOLD
    ]
