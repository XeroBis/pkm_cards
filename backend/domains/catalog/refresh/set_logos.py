"""Downloads each set's logo/symbol images straight from the URLs captured
in its DATA/ header HTML (see catalog_refresh/html_import.py) -- no more
matching set_code against tcgdex/pokemontcg.io by name or a hand-verified
code table, since pokecardex's own CDN URLs are already sitting in the saved
HTML.
"""

import logging
from pathlib import Path

import requests

from domains.catalog.refresh import html_import

logger = logging.getLogger(__name__)

_TIMEOUT = 30


def _download(url: str, dest_path: Path) -> bool:
    try:
        resp = requests.get(url, timeout=_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as e:
        logger.warning("Could not download set image %s: %s", url, e)
        return False
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(resp.content)
    return True


def scrape_logos_symbols(
    data_dir: Path, data_root: Path = html_import.DATA_ROOT
) -> int:
    """Downloads each set's EN/FR logo and symbol (deduped: the symbol URL
    is the same for both languages in the saved HTML, so it's fetched once)
    into data_dir/<series>/<set_code>/. Skips files already on disk -- safe
    to re-run. Returns how many sets had at least one file newly
    downloaded."""
    updated = 0
    for series, set_code, set_dir in html_import.iter_data_sets(data_root):
        try:
            header = html_import.parse_set_header(set_dir, set_code)
        except FileNotFoundError:
            continue

        out_dir = data_dir / series / set_code
        changed = False

        logo_en_path = out_dir / f"{set_code}_logo_EN.png"
        if header.logo_url_en and not logo_en_path.exists():
            changed = _download(header.logo_url_en, logo_en_path) or changed

        logo_fr_path = out_dir / f"{set_code}_logo_FR.png"
        if header.logo_url_fr and not logo_fr_path.exists():
            changed = _download(header.logo_url_fr, logo_fr_path) or changed

        symbol_path = out_dir / f"{set_code}_symbol.png"
        if header.symbol_url and not symbol_path.exists():
            changed = _download(header.symbol_url, symbol_path) or changed

        if changed:
            updated += 1

    logger.info("Set logos/symbols: downloaded new file(s) for %d set(s)", updated)
    return updated
