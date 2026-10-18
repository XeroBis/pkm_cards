"""Downloads scan images for every card_catalog / card_catalog_variants row
that's missing one -- standard prints and reverse/ball-pattern variants
alike, no distinction in how each is fetched. Every row this module reads
already carries its own scan URL(s) (English/French), written directly by
catalog_refresh/html_import.py from the DATA/ grid HTML -- this module never
probes or guesses a URL, it only requests ones already known to exist. See
documentation/decisions.md's "Reverse Holo Variant Types".
"""

import logging
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

import requests
from sqlalchemy.orm import Session

from domains.catalog.refresh import html_import
from domains.catalog.refresh.name_normalize import slugify
from domains.shared import models

logger = logging.getLogger(__name__)

_CONCURRENCY = 8
_REQUEST_DELAY = 0.1  # be a reasonable citizen against a third party's CDN
_TIMEOUT = 10


@dataclass
class _Download:
    """One known scan URL and the main-thread work to persist its response."""

    url: str
    filepath: Path
    row: models.CardCatalog
    apply: Callable[[], None]
    is_standard: bool


def _fetch_image(url: str) -> bytes | None:
    try:
        response = requests.get(url, timeout=_TIMEOUT, allow_redirects=False)
    except requests.RequestException:
        logger.debug("Image download failed (network error): %s", url)
        return None
    finally:
        time.sleep(_REQUEST_DELAY)
    if response.status_code == 200:
        return response.content
    return None


def _fetch_concurrently(downloads: list[_Download]):
    """Yield completed requests while keeping only a bounded number in flight."""
    iterator = iter(downloads)
    with ThreadPoolExecutor(max_workers=_CONCURRENCY) as executor:
        pending: dict[Future[bytes | None], _Download] = {}

        def submit_next() -> bool:
            try:
                download = next(iterator)
            except StopIteration:
                return False
            pending[executor.submit(_fetch_image, download.url)] = download
            return True

        for _ in range(min(_CONCURRENCY, len(downloads))):
            submit_next()
        while pending:
            completed, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                download = pending.pop(future)
                yield download, future.result()
                submit_next()


def _filename_stem(
    row: models.CardCatalog, source_url: str | None, variant_type: str
) -> str:
    """Return a stable, unique filename stem for a card scan.

    World Championship grids reuse physical card numbers. Their CDN URL's
    final numeric segment is instead a unique grid slot, so retain it in the
    saved filename as well as in the temporary pending path.
    """
    scan_slot = ""
    if row.series == "World Championships":
        scan_slot = f"{html_import.scan_slot_for(source_url, row.card_number)}_"
    return f"{scan_slot}{row.card_number}_{slugify(row.name)}_{variant_type}"


def image_path_for(
    row: models.CardCatalog,
    data_dir: Path,
    source_url: str | None,
    variant_type: str,
    language: str,
) -> Path:
    """Return the on-disk path used for a downloaded catalog scan.

    Kept separate from the download loop so archive import can reconnect a
    newly-created catalog's temporary paths to scans restored from backup.
    """
    stem = _filename_stem(row, source_url, variant_type)
    return (
        data_dir
        / row.series
        / row.set_code
        / "cards"
        / f"{stem}_{language.upper()}.jpg"
    )


def use_energies_french_fallback(row: models.CardCatalog) -> bool:
    """Use a saved French standard scan when an Energies EN scan is unavailable."""
    if (
        row.series == "Energies"
        and row.image_path.startswith("__pending__/")
        and row.image_path_fr
    ):
        row.image_path = row.image_path_fr
        return True
    return False


def scrape_images(
    db: Session,
    data_dir: Path,
    data_root: Path = html_import.DATA_ROOT,
    on_standard_image_saved: Callable[[Path], None] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> int:
    """Downloads every still-missing scan across the whole catalog: each
    card_catalog row's standard EN/US + FR scans, and each
    card_catalog_variants row's own EN/US + FR scans (reverse, ball-pattern,
    ...) -- same fetch, same per-set folder layout, only the destination
    column differs (card_catalog.image_path/image_path_fr for `standard`,
    the variant row's own image_path_us/image_path_fr otherwise), since
    that's where the rest of the app already expects to find each one (see
    documentation/data-model.md's `card_catalog`/`card_catalog_variants`).
    Returns how many card rows received at least one image (both languages of
    one card still count once). When supplied, `on_progress(done, total)`
    counts every missing image URL that has been attempted, so EN and FR
    scans (and each variant) are visible independently in the UI."""
    downloaded_card_ids: set[int] = set()
    sets: list[tuple[str, str, Path, list[models.CardCatalog]]] = []
    total = 0
    for series, set_code, set_dir in html_import.iter_data_sets(data_root):
        rows = (
            db.query(models.CardCatalog)
            .filter(models.CardCatalog.set_code == set_code)
            .all()
        )
        if not rows:
            continue
        sets.append((series, set_code, set_dir, rows))
        for row in rows:
            if row.image_path.startswith("__pending__/"):
                standard = next(
                    (v for v in row.variants if v.variant_type == "standard"), None
                )
                total += int(
                    bool(standard.source_url_en if standard else row.source_url)
                )
                total += int(bool(standard.source_url_fr if standard else None))
            for variant in row.variants:
                if (
                    variant.variant_type != "standard"
                    and not variant.image_path_us
                    and not variant.image_path_fr
                ):
                    total += int(bool(variant.source_url_en))
                    total += int(bool(variant.source_url_fr))

    done = 0
    if on_progress:
        on_progress(done, total)

    for series, set_code, set_dir, rows in sets:
        downloads: list[_Download] = []
        for row in rows:
            if row.image_path.startswith("__pending__/"):
                standard = next(
                    (v for v in row.variants if v.variant_type == "standard"), None
                )
                url_en = standard.source_url_en if standard else row.source_url
                url_fr = standard.source_url_fr if standard else None

                if url_en:
                    filepath = image_path_for(row, data_dir, url_en, "standard", "en")
                    downloads.append(
                        _Download(
                            url_en,
                            filepath,
                            row,
                            lambda row=row, filepath=filepath: setattr(
                                row, "image_path", str(filepath.relative_to(data_dir))
                            ),
                            True,
                        )
                    )

                if url_fr:
                    filepath = image_path_for(row, data_dir, url_fr, "standard", "fr")
                    downloads.append(
                        _Download(
                            url_fr,
                            filepath,
                            row,
                            lambda row=row, filepath=filepath: setattr(
                                row,
                                "image_path_fr",
                                str(filepath.relative_to(data_dir)),
                            ),
                            True,
                        )
                    )

            for variant in row.variants:
                if variant.variant_type == "standard":
                    continue
                if variant.image_path_us or variant.image_path_fr:
                    continue
                if not variant.source_url_en and not variant.source_url_fr:
                    continue

                if variant.source_url_en:
                    filepath = image_path_for(
                        row,
                        data_dir,
                        variant.source_url_en,
                        variant.variant_type,
                        "en",
                    )
                    downloads.append(
                        _Download(
                            variant.source_url_en,
                            filepath,
                            row,
                            lambda variant=variant, filepath=filepath: setattr(
                                variant,
                                "image_path_us",
                                str(filepath.relative_to(data_dir)),
                            ),
                            False,
                        )
                    )

                if variant.source_url_fr:
                    filepath = image_path_for(
                        row,
                        data_dir,
                        variant.source_url_fr,
                        variant.variant_type,
                        "fr",
                    )
                    downloads.append(
                        _Download(
                            variant.source_url_fr,
                            filepath,
                            row,
                            lambda variant=variant, filepath=filepath: setattr(
                                variant,
                                "image_path_fr",
                                str(filepath.relative_to(data_dir)),
                            ),
                            False,
                        )
                    )

        remaining_by_card_id: dict[int, int] = {}
        for download in downloads:
            remaining_by_card_id[download.row.id] = (
                remaining_by_card_id.get(download.row.id, 0) + 1
            )
        cards_total = len(remaining_by_card_id)
        if not downloads:
            continue
        cards_finished = 0
        set_downloaded_card_ids: set[int] = set()
        logger.info(
            "scrape_images: %s/%s: downloading %d scan(s) for %d card(s)",
            series,
            set_code,
            len(downloads),
            cards_total,
        )
        for download, image_bytes in _fetch_concurrently(downloads):
            done += 1
            if on_progress:
                on_progress(done, total)
            if image_bytes is not None:
                download.filepath.parent.mkdir(parents=True, exist_ok=True)
                download.filepath.write_bytes(image_bytes)
                download.apply()
                downloaded_card_ids.add(download.row.id)
                set_downloaded_card_ids.add(download.row.id)
                if download.is_standard and on_standard_image_saved:
                    on_standard_image_saved(download.filepath)

            card_id = download.row.id
            remaining_by_card_id[card_id] -= 1
            if remaining_by_card_id[card_id] == 0:
                cards_finished += 1
                if cards_finished % 100 == 0 or cards_finished == cards_total:
                    logger.info(
                        "scrape_images: %s/%s: completed %d/%d card(s) "
                        "(%d with scan(s) saved)",
                        series,
                        set_code,
                        cards_finished,
                        cards_total,
                        len(set_downloaded_card_ids),
                    )

        # A few dedicated Energies cards have no retrievable EN scan despite
        # having a French one. Keep their required canonical path usable.
        for row in rows:
            use_energies_french_fallback(row)
        db.commit()
        logger.info(
            "scrape_images: %s/%s: finished %d/%d card(s), %d with scan(s) saved",
            series,
            set_code,
            cards_finished,
            cards_total,
            len(set_downloaded_card_ids),
        )

    downloaded = len(downloaded_card_ids)
    logger.info("scrape_images: downloaded image(s) for %d card(s)", downloaded)
    return downloaded
