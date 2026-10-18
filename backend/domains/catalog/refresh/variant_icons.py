"""Cache original Pokécardex variant badges referenced in saved DATA/ HTML."""

import logging
from pathlib import Path

from bs4 import BeautifulSoup

from domains.catalog.refresh import html_import
from domains.catalog.refresh.set_logos import _download

logger = logging.getLogger(__name__)

_BASE = "https://pokecardex.b-cdn.net/assets/images/"


def variant_icon_sources() -> dict[str, str]:
    """Known filenames and exact source URLs, including the two SVG exceptions."""
    sources = {
        "standard.svg": f"{_BASE}card_normale.svg",
        "reverse.svg": f"{_BASE}card_reverse.svg",
    }
    sources.update(
        {
            f"{variant}.png": f"{_BASE}versions/version_{version_id}.png"
            for version_id, variant in html_import.VERSION_ID_TO_VARIANT.items()
            if version_id != 2
        }
    )
    return sources


def download_variant_icons(
    data_dir: Path, data_root: Path = html_import.DATA_ROOT
) -> dict:
    """Download missing badges only when their exact URL occurs in local HTML.

    Existing files are preserved. Symbols absent from current HTML are skipped;
    CDN failures are reported as unavailable and retried on the next run.
    """
    observed = set()
    for path in data_root.rglob("*.html"):
        soup = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")
        observed.update(img.get("src") for img in soup.find_all("img"))

    sources = variant_icon_sources()

    downloaded = 0
    failures = []
    for filename, url in sources.items():
        if url not in observed:
            continue
        dest = data_dir / "variant-icons" / filename
        if dest.is_file():
            continue
        if _download(url, dest):
            downloaded += 1
        else:
            failures.append(filename)
    if failures:
        logger.warning("Variant symbols unavailable (will retry): %s", failures)
    return {
        "variant_icons_downloaded": downloaded,
        "variant_icons_unavailable": failures,
    }


def variant_icon_fallback(filename: str) -> str:
    """Neutral source-ID badge while the original is unavailable; never cached."""
    variant = filename.rsplit(".", 1)[0]
    version_id = next(
        (
            str(key)
            for key, value in html_import.VERSION_ID_TO_VARIANT.items()
            if value == variant
        ),
        "S",
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        "<title>Variant symbol unavailable</title>"
        '<rect x="8" y="4" width="84" height="92" rx="12" '
        'fill="#64748b" stroke="#242424" stroke-width="4"/>'
        '<text x="50" y="60" text-anchor="middle" font-family="sans-serif" '
        f'font-size="30" fill="white">{version_id}</text></svg>'
    )
