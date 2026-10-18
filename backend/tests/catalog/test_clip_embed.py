"""Automated regression tests for the Card Scan CLIP matching pipeline
(catalog_refresh/clip_embed.py -- see documentation/decisions.md's "Card
Scan Recognition"). Replaces the old scripts/test_scan_pipeline.py manual
harness, which needed a folder of real camera photos supplied by hand and
wasn't runnable in CI; these generate their own test images in code instead,
so the same round trip (embed a reference image, reload the in-memory
index, query with a fresh embedding of "the same card") is verified on
every test run with no external files.

Loads the real CLIP model (open_clip's ViT-B-32-quickgelu), so these are
slower than a typical unit test and need the model weights available (see
architecture.md's "Key Constraints" for the one-time Hugging Face download)
-- there's no mocking the model itself, since the whole point is to verify
its actual embeddings behave the way matching depends on.
"""

from pathlib import Path

from PIL import Image

from domains.catalog.refresh import clip_embed
from tests.conftest import make_catalog_card

# Plain solid-color squares are enough for CLIP to reliably tell apart --
# no need for real card artwork just to test the matching plumbing.
_RED = (220, 30, 30)
_BLUE = (30, 60, 220)
_GREEN = (40, 200, 90)


def _make_test_image(path: Path, color: tuple[int, int, int]) -> Path:
    Image.new("RGB", (224, 224), color).save(path)
    return path


def test_find_closest_match_recognizes_its_own_reference_image(db_session, tmp_path):
    """The same round trip Card Scan runs live: a card's reference image is
    embedded and stored, then a *fresh* embedding of that same image (as if
    just captured from a camera) should match back to that exact card, at
    high similarity."""
    red_path = _make_test_image(tmp_path / "red.jpg", _RED)
    blue_path = _make_test_image(tmp_path / "blue.jpg", _BLUE)

    red_card = make_catalog_card(db_session, image_path=str(red_path))
    blue_card = make_catalog_card(db_session, image_path=str(blue_path))
    red_card.image_embedding = clip_embed.compute_embedding(red_path)
    blue_card.image_embedding = clip_embed.compute_embedding(blue_path)
    db_session.commit()

    clip_embed.reload(db_session)

    query_embedding = clip_embed.compute_embedding(red_path)
    match = clip_embed.find_closest_match(query_embedding, "en")

    assert match is not None
    matched_id, similarity = match
    assert matched_id == red_card.id
    assert matched_id != blue_card.id
    assert similarity > clip_embed.MATCH_SIMILARITY_THRESHOLD


def test_find_closest_match_returns_none_when_nothing_is_close_enough(
    db_session, tmp_path
):
    """A query with no catalog embedding loaded at all (an empty index for
    that language) can't match anything -- see find_closest_match()'s
    'matrix is None or matrix.shape[0] == 0' short-circuit."""
    clip_embed.reload(db_session)  # nothing in the DB yet -- both indexes empty

    query_path = _make_test_image(tmp_path / "green.jpg", _GREEN)
    query_embedding = clip_embed.compute_embedding(query_path)

    assert clip_embed.find_closest_match(query_embedding, "en") is None
    assert clip_embed.find_closest_match(query_embedding, "fr") is None


def test_language_indexes_are_searched_independently(db_session, tmp_path):
    """A card embedded only in French shouldn't be findable via an 'en'
    scan, and vice versa -- see documentation/decisions.md's "Card Scan
    Recognition" for why EN/FR are two separate indexes, not one merged
    'closest of either' list like the old phash design."""
    fr_path = _make_test_image(tmp_path / "fr_only.jpg", _BLUE)
    card = make_catalog_card(db_session, image_path=str(tmp_path / "fr_only_en.jpg"))
    card.image_embedding_fr = clip_embed.compute_embedding(fr_path)
    db_session.commit()

    clip_embed.reload(db_session)

    query_embedding = clip_embed.compute_embedding(fr_path)
    assert clip_embed.find_closest_match(query_embedding, "en") is None
    fr_match = clip_embed.find_closest_match(query_embedding, "fr")
    assert fr_match is not None
    assert fr_match[0] == card.id


def test_backfill_skips_world_championship_sets(db_session, tmp_path):
    """WC/reprint sets are never embedded -- see clip_embed.py's module
    docstring and decisions.md's "Card Scan Recognition"."""
    images_dir = tmp_path / "images"
    images_dir.mkdir()
    normal_image = _make_test_image(images_dir / "normal.jpg", _RED)
    wdc_image = _make_test_image(images_dir / "wdc.jpg", _BLUE)

    normal_card = make_catalog_card(
        db_session, image_path=str(normal_image.relative_to(tmp_path))
    )
    wdc_card = make_catalog_card(
        db_session,
        image_path=str(wdc_image.relative_to(tmp_path)),
        series="World Championships",
    )

    updated = clip_embed.backfill_missing_embeddings(db_session, tmp_path)

    db_session.refresh(normal_card)
    db_session.refresh(wdc_card)
    assert updated == 1
    assert normal_card.image_embedding is not None
    assert wdc_card.image_embedding is None


def test_backfill_reports_progress_and_persists_in_batches(db_session, tmp_path):
    """on_progress(done, total) is called once per batch, ending at
    (total, total) -- see BATCH_SIZE's docstring for why work is batched."""
    images_dir = tmp_path / "images"
    images_dir.mkdir()
    for i in range(3):
        image_path = images_dir / f"card_{i}.jpg"
        _make_test_image(image_path, _RED)
        make_catalog_card(db_session, image_path=str(image_path.relative_to(tmp_path)))

    progress_calls = []
    updated = clip_embed.backfill_missing_embeddings(
        db_session,
        tmp_path,
        on_progress=lambda done, total: progress_calls.append((done, total)),
    )

    assert updated == 3
    assert progress_calls[-1] == (3, 3)
