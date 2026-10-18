"""Picks language-specific catalog display fields for a viewer.

card_catalog.image_path is the canonical English/US scan and the stable
identifier collection export-import round trips match cards by (see
domains/collection/router.py) -- never resolved by language. Deck export/import instead
uses set_code and card_number. card_catalog.image_path_fr (downloaded straight
from the DATA/ French grid HTML, see
domains/catalog/refresh/image_scraper.py::scrape_images()) is only ever
substituted into *display* responses (CardCatalogOut, CardOut,
DeckCardOut, etc.), never into the export/import DTOs
(CollectionExportItem, CardCatalogExportItem) or the public set-share DTOs,
which must keep
matching image_path against the DB column unchanged.
"""

import os
from functools import lru_cache
from pathlib import Path


def resolve_image_path(catalog_card, language: str | None) -> str:
    if language == "fr" and catalog_card.image_path_fr:
        return catalog_card.image_path_fr
    return catalog_card.image_path


def resolve_display_name(catalog_card, language: str | None) -> str:
    """Return the name matching the viewer's selected card language.

    ``display_name`` is populated from the French DATA grid and already
    falls back to the English ``name`` when no French name is available.
    Display-only responses use this helper; export/import payloads retain
    the canonical English name used for stable matching.
    """
    if language == "fr" and catalog_card.display_name:
        return catalog_card.display_name
    return catalog_card.name


def resolve_set_name(catalog_card, language: str | None) -> str:
    """Return the set title matching the viewer's selected language."""
    if language == "fr" and catalog_card.set_name_fr:
        return catalog_card.set_name_fr
    return catalog_card.set_name


@lru_cache(maxsize=1)
def _series_names() -> dict[str, str]:
    """Read optional ``DATA/<series>/name.txt`` French/English labels.

    The series folder name remains the stable grouping and image-path key.
    ``name.txt`` supplies only the label shown to French viewers.
    """
    data_root = Path(os.environ.get("CATALOG_DATA_ROOT", "DATA"))
    if not data_root.is_dir():
        # This module lives at backend/domains/shared/, while DATA/ is at the
        # project root. CATALOG_DATA_ROOT is always preferred in containers.
        data_root = Path(__file__).resolve().parents[3] / "DATA"
    if not data_root.is_dir():
        return {}

    names: dict[str, str] = {}
    for series_dir in data_root.iterdir():
        name_file = series_dir / "name.txt"
        if not series_dir.is_dir() or not name_file.is_file():
            continue
        try:
            header, values = name_file.read_text(encoding="utf-8").splitlines()[:2]
            columns = dict(zip(header.split(","), values.split(","), strict=True))
            if columns.get("fr"):
                names[series_dir.name] = columns["fr"]
        except (OSError, ValueError):
            continue
    return names


def resolve_series_name(series: str | None, language: str | None) -> str | None:
    """Return a display label while retaining ``series`` as the raw key."""
    if series is None or language != "fr":
        return series
    return _series_names().get(series, series)
