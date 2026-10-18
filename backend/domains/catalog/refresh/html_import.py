"""Imports the card catalog from hand-saved pokecardex.com HTML under the
project's DATA/ folder (mounted read-only into the backend container at
/catalog-source -- see docker-compose.yml) instead of live-scraping any
third-party site.

DATA/<series>/<set_code>/ holds, per set:
  {code}_en_header.html / {code}_fr_header.html -- title, logo/symbol URLs,
    release date, card count, secret count (one file per language, since the
    logo URL differs EN vs FR; the symbol URL doesn't).
  {code}_en.html / {code}_fr.html -- an ordered grid of one <img> per card
  slot, alt="{Name} {number}/{total}", src = pokecardex scan CDN URL for
    that slot. The card number is taken from the final numeric segment of
    the scan URL, not the alt text, which can be incorrect (or, for World
    Championships, simply a display-grid position rather than the card's
    physical number). Row i of the EN grid and row i of the FR grid are the
    same card. The dedicated Energies set is an exception: its alt text has
    no card ID and its CDN number is not its grid order, so its card
    numbers are assigned by grid position.
  {code}_rarity.txt -- "id,rarity" CSV, one row per slot in the same order
    as the grids. The id's zero-padding width varies per set (e.g. "001" vs
    "01"), so rows are matched by position, not by parsing/padding the id.

`series` (the top-level folder name, e.g. "Mega Evolution", "Scarlet &
Violet", "World Championships") is stored as-is on card_catalog.series --
there's no separate derived "category" grouping the way the old
pkmncards.com-driven scraper had (see documentation/decisions.md's
"DATA/-driven catalog import").

Each card slot's grid `<img>` isn't just the standard scan -- a set that has
reverse/ball-pattern prints shows one such `<img>` per variant, side by side
in the same slot (a "Standard"/"Reverse"/"Reverse (Pokéball)"/... toggle
whose every state is present in the static DOM, not just the active one).
This module parses all of them, keyed by the numeric `versionId` segment in
each `<img>`'s CDN URL (absent for `standard`) -- see VERSION_ID_TO_VARIANT
below -- and upserts one card_catalog_variants row per variant found, with
that variant's own scan URL(s). See documentation/decisions.md's "Reverse
Holo Variant Types".

This module only parses local files -- no network calls. Downloading the
actual scan image bytes for every card_catalog/card_catalog_variants row
this writes (catalog_refresh/image_scraper.py) and set logos/symbols
(catalog_refresh/set_logos.py) are separate steps.
"""

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup
from sqlalchemy.orm import Session, selectinload

from domains.shared import models

logger = logging.getLogger(__name__)

# Docker mounts the checked-out project DATA/ folder outside /app so it does
# not create a nested backend/DATA mount-point on the host.  The relative
# default keeps scripts and tests runnable from the project root.
DATA_ROOT = Path(os.environ.get("CATALOG_DATA_ROOT", "DATA"))

_MONTHS = {
    "January": 1,
    "February": 2,
    "March": 3,
    "April": 4,
    "May": 5,
    "June": 6,
    "July": 7,
    "August": 8,
    "September": 9,
    "October": 10,
    "November": 11,
    "December": 12,
}
_RELEASE_DATE_RE = re.compile(r"(" + "|".join(_MONTHS) + r")\s+(\d{1,2}),\s*(\d{4})")
_ALT_TEXT_RE = re.compile(r"^(.*)\s+(\S+)/(\S+)$")
# Both regexes exist only to strip a trailing number (and, for
# _ALT_TEXT_RE, a "/total") off the alt text to recover the card's plain
# name -- the number itself is never used as the card_number (see
# _SCAN_URL_RE below). Promo/no-fixed-count sets (e.g. MEP, SVP) have alt
# text with just a number and no "/total" (e.g. "Alakazam 003"); World
# Championship Deck sets sometimes have neither, just a trailing em dash
# (e.g. "Arven —") -- both fall back to _NUMBER_ONLY_RE, and if even that
# doesn't match, the alt text is used verbatim as the name.
_NUMBER_ONLY_RE = re.compile(r"^(.*?)\s+(\d+)$")
# Matches any scan URL, standard or versioned -- .../sets/{code}/{FR|US}/{n}.jpg
# for a standard print, .../sets/{code}/{FR|US}/{version_id}/{n}.jpg for a
# reverse/ball-pattern variant. Group 1 (version_id) is None for a standard
# print; group 2 is the card's authoritative number within the set.
_SCAN_URL_RE = re.compile(r"/sets/[^/]+/(?:FR|US)/(?:(\d+)/)?(\d+)\.jpg")

# versionId -> variant_type, reverse-engineered from pokecardex's own public
# JS bundle and saved HTML (see documentation/variant-audit.md). A card slot's
# <img> with no version-id segment at all is the `standard` print.
VERSION_ID_TO_VARIANT: dict[int, str] = {
    2: "reverse",
    7: "winner_promo",
    12: "stamp_league",
    13: "stamp_professor_program",
    21: "stamp_regional_championships",
    23: "stamp_pokemon_day",
    33: "stamp_league_cup",
    34: "stamp_euic",
    35: "stamp_ocic",
    36: "stamp_laic",
    37: "stamp_naic",
    38: "holo_mirage",
    39: "holo_cosmos",
    48: "non_holo",
    49: "stamp_pokemon_tcg_gym",
    51: "text_error_before_errata",
    55: "staff_regional_championships",
    56: "staff_prerelease",
    63: "staff_league_cup",
    64: "staff_euic",
    65: "staff_ocic",
    66: "staff_laic",
    67: "staff_naic",
    68: "holo_mirror",
    71: "holo_cracked_ice",
    74: "holo_sheen",
    77: "1st_place_league_challenge",
    78: "2nd_place_league_challenge",
    79: "3rd_place_league_challenge",
    80: "4th_place_league_challenge",
    81: "holo_water_web",
    82: "top_8_euic",
    83: "top_8_ocic",
    84: "top_8_laic",
    85: "top_8_naic",
    86: "champion_euic",
    87: "champion_ocic",
    88: "champion_laic",
    89: "champion_naic",
    90: "holo_sequin",
    97: "stamp_gamestop",
    98: "stamp_eb_games",
    101: "stamp_25th_anniversary",
    102: "stamp_play_pokemon",
    104: "ditto_sticker",
    105: "with_pogo_code",
    107: "stamp_pokemon_center",
    110: "stamp_iono_s_gadgets",
    111: "metal",
    112: "champion_professor_program",
    113: "top_8_professor_program",
    114: "staff_professor_program",
    115: "worlds_staff",
    116: "worlds_top_thirty_two",
    117: "worlds_top_sixteen",
    118: "worlds_quarter_finalist",
    119: "worlds_semi_finalist",
    120: "worlds_finalist",
    121: "worlds_champion",
    122: "stamp_asia_championship_series",
    123: "stamp_pokemon_together",
    124: "top_8_championships_hong_kong_en",
    125: "champion_championships_hong_kong_en",
    126: "staff_championships_hong_kong_en",
    127: "stamp_championships_hong_kong_en",
    128: "stamp_championships_malaysia",
    129: "stamp_championships_singapore",
    130: "stamp_championships_philippines",
    131: "staff_championships_malaysia",
    132: "staff_championships_singapore",
    133: "staff_championships_philippines",
    134: "top_8_championships_malaysia",
    135: "top_8_championships_singapore",
    136: "top_8_championships_philippines",
    137: "champion_championships_malaysia",
    138: "champion_championships_singapore",
    139: "champion_championships_philippines",
    140: "stamp_philippines_league_regional",
    141: "stamp_singapore_league_regional",
    142: "stamp_pokemon_tcg_beginner_s_session",
    150: "holo_acid_wash",
    151: "stamp_malaysia_league_regional",
    152: "stamp_hong_kong_en_league_regional",
    153: "holo_line",
    154: "holo_star",
    159: "stamp_set_logo",
    177: "without_stamp",
    178: "holo_confetti",
    179: "stamp_eb_games_canada",
    181: "cosmos_reverse",
    183: "stamp_world_championships_2024",
    184: "stamp_7_eleven",
    185: "stamp_rain_city_showcase",
    186: "stamp_premier_ball_league",
    187: "stamp_great_ball_league",
    188: "stamp_ultra_ball_league",
    189: "stamp_horizons_the_series",
    190: "stamp_premier_ball_league_judge",
    191: "alternative_pokedex_description",
    193: "yellow_double_star_rarity_special_illustration_rare",
    203: "stamp_master_ball_league",
    204: "stamp_master_ball_league_judge",
    205: "top_4_professor_program",
    206: "stamp_thank_you",
    208: "stamp_set_logo_right",
    209: "stamp_set_logo_left",
    210: "stamp_asia_promo",
    211: "stamp_trick_or_trade",
    212: "gold_signature",
    220: "finalist_professor_program",
    221: "stamp_fossil_museum",
    224: "stamp_pokemonxp",
    229: "stamp_what_s_your_favorite",
    94: "reverse_pokeball",
    197: "reverse_masterball",
    214: "reverse_friendball",
    215: "reverse_loveball",
    216: "reverse_duskball",
    217: "reverse_quickball",
    218: "reverse_rocketball",
}


@dataclass(frozen=True)
class ParsedSetHeader:
    set_name: str
    set_name_fr: str
    logo_url_en: str | None
    logo_url_fr: str | None
    symbol_url: str | None
    release_date: __import__("datetime").date | None
    card_count: int | None


@dataclass(frozen=True)
class ParsedCardSlot:
    name_en: str
    name_fr: str
    card_number: str
    rarity: str | None
    supertype: str | None
    scan_url_en: str | None
    scan_url_fr: str | None
    # variant_type -> {"en": url_or_none, "fr": url_or_none}, one entry per
    # variant this slot's grid HTML shows (always includes "standard",
    # mirroring scan_url_en/scan_url_fr above).
    variants: dict[str, dict[str, str | None]]


def iter_data_sets(data_root: Path = DATA_ROOT):
    """Yields (series, set_code, set_dir) for every set folder under
    data_root, e.g. ("Mega Evolution", "PBL", DATA_ROOT/"Mega Evolution"/"PBL")."""
    if not data_root.is_dir():
        return
    for series_dir in sorted(p for p in data_root.iterdir() if p.is_dir()):
        for set_dir in sorted(p for p in series_dir.iterdir() if p.is_dir()):
            yield series_dir.name, set_dir.name, set_dir


def _parse_release_date(text: str):
    import datetime

    match = _RELEASE_DATE_RE.search(text)
    if not match:
        return None
    month_name, day, year = match.groups()
    return datetime.date(int(year), _MONTHS[month_name], int(day))


def parse_set_header(set_dir: Path, code: str) -> ParsedSetHeader:
    en_path = set_dir / f"{code}_en_header.html"
    fr_path = set_dir / f"{code}_fr_header.html"
    en_soup = BeautifulSoup(en_path.read_text(encoding="utf-8"), "html.parser")
    fr_soup = BeautifulSoup(fr_path.read_text(encoding="utf-8"), "html.parser")

    set_name = en_soup.find("h1").get_text(strip=True) if en_soup.find("h1") else code
    set_name_fr = (
        fr_soup.find("h1").get_text(strip=True) if fr_soup.find("h1") else set_name
    )

    logo_img = en_soup.find("img", src=re.compile(r"/logos/"))
    logo_url_en = logo_img["src"] if logo_img else None
    logo_img_fr = fr_soup.find("img", src=re.compile(r"/logos/"))
    logo_url_fr = logo_img_fr["src"] if logo_img_fr else None

    symbol_img = en_soup.find("img", src=re.compile(r"/symboles/"))
    symbol_url = symbol_img["src"] if symbol_img else None

    body_text = en_soup.get_text(" ", strip=True)
    release_date = _parse_release_date(body_text)

    card_count = None
    count_match = re.search(r"(\d+)\s+cards\b", body_text)
    if count_match:
        card_count = int(count_match.group(1))

    return ParsedSetHeader(
        set_name=set_name,
        set_name_fr=set_name_fr,
        logo_url_en=logo_url_en,
        logo_url_fr=logo_url_fr,
        symbol_url=symbol_url,
        release_date=release_date,
        card_count=card_count,
    )


def _parse_grid(
    grid_path: Path,
) -> list[tuple[str, str, dict[str, str]]]:
    """Returns [(name, card_number, {variant_type: scan_url})] in slot
    order. card_number comes from the scan URL's final numeric segment for
    every set, including World Championships -- its alt text's number is
    ignored for identity since alt numbers can be wrong (or, for World
    Championships, are the card's number in its original set rather than
    its own).

    A card slot with reverse/ball-pattern prints shows one <img> per
    variant, back to back in the DOM, all sharing the same alt text --
    consecutive <img>s with identical (name, card_number) are grouped into the
    same slot's variants dict rather than treated as separate slots."""
    if not grid_path.exists():
        return []
    soup = BeautifulSoup(grid_path.read_text(encoding="utf-8"), "html.parser")
    slots: list[tuple[str, str, dict[str, str]]] = []
    current_key: tuple[str, str] | None = None
    current_variants: dict[str, str] = {}
    for img in soup.find_all("img", alt=True):
        # Only the actual card-scan <img>s point at the scan CDN's
        # /sets/ path -- everything else (the placeholder, UI toggle
        # icons like "Standard"/language flags) is filtered out here
        # rather than by alt text, since alt text shape varies a lot
        # across products.
        src = img.get("src") or ""
        match_url = _SCAN_URL_RE.search(src)
        if not match_url:
            continue
        version_id = match_url.group(1)
        card_number = match_url.group(2)
        variant_type = (
            VERSION_ID_TO_VARIANT.get(int(version_id), None)
            if version_id
            else "standard"
        )
        if variant_type is None:
            # An unrecognized version id -- skip rather than guess.
            continue

        alt = img["alt"]
        match = _ALT_TEXT_RE.match(alt) or _NUMBER_ONLY_RE.match(alt)
        name = match.group(1) if match else alt
        name = name.strip(" —-")
        key = (name, card_number)

        if key != current_key:
            if current_key is not None:
                slots.append((current_key[0], current_key[1], current_variants))
            current_key = key
            current_variants = {}
        current_variants[variant_type] = src
    if current_key is not None:
        slots.append((current_key[0], current_key[1], current_variants))
    return slots


def _parse_rarity(rarity_path: Path) -> list[tuple[str, str | None, str | None]]:
    """Returns [(id, rarity, supertype)] in row order (skipping the header
    row). supertype is an optional third CSV column ("id,rarity,supertype")
    -- not every set's rarity.txt has been updated to carry it yet, in
    which case it's None for every row in that file. `id` itself is unused
    by parse_set_cards (card_number always comes from the grid HTML), kept
    here only because rows are matched to grid slots by position."""
    if not rarity_path.exists():
        return []
    lines = rarity_path.read_text(encoding="utf-8").splitlines()
    rows = []
    for line in lines[1:]:
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        row_id = parts[0] if parts else None
        rarity = parts[1] if len(parts) > 1 else None
        supertype = parts[2] if len(parts) > 2 and parts[2] else None
        rows.append((row_id, rarity, supertype))
    return rows


def scan_slot_for(scan_url: str | None, fallback: str) -> str:
    """Return the CDN grid slot, falling back when a saved URL is malformed."""
    match = _SCAN_URL_RE.search(scan_url or "")
    return match.group(2) if match else fallback


def _pending_image_path(set_code: str, card_number: str, scan_url: str | None) -> str:
    """Returns a unique temporary image path before a scan is downloaded.

    World Championships can have several physical cards with the same
    card_number, so the scan URL's grid slot disambiguates their placeholders.
    """
    scan_slot = scan_slot_for(scan_url, card_number)
    return f"__pending__/{set_code}/{scan_slot}_{card_number}"


def parse_set_cards(
    set_dir: Path,
    code: str,
    *,
    use_grid_position_number: bool = False,
) -> list[ParsedCardSlot]:
    en_slots = _parse_grid(set_dir / f"{code}_en.html")
    fr_slots = _parse_grid(set_dir / f"{code}_fr.html")
    rarities = _parse_rarity(set_dir / f"{code}_rarity.txt")

    slots = []
    for i, (name_en, scan_number, variants_en) in enumerate(en_slots):
        name_fr, _scan_number_fr, variants_fr = (
            fr_slots[i] if i < len(fr_slots) else (name_en, scan_number, {})
        )
        _row_id, rarity, supertype = (
            rarities[i] if i < len(rarities) else (None, None, None)
        )
        # The dedicated Energies grid has neither card IDs in its alt text
        # nor meaningful numeric CDN filenames, so its stable identifiers
        # are the cards' positions in the saved HTML. Every other set,
        # including World Championships, is identified by its scan URL's
        # slot number.
        if use_grid_position_number:
            card_number = str(i + 1)
        else:
            card_number = scan_number

        variants: dict[str, dict[str, str | None]] = {}
        for variant_type in variants_en.keys() | variants_fr.keys():
            variants[variant_type] = {
                "en": variants_en.get(variant_type),
                "fr": variants_fr.get(variant_type),
            }

        slots.append(
            ParsedCardSlot(
                name_en=name_en,
                name_fr=name_fr,
                card_number=card_number,
                rarity=rarity,
                supertype=supertype,
                scan_url_en=variants_en.get("standard"),
                scan_url_fr=variants_fr.get("standard"),
                variants=variants,
            )
        )
    return slots


def import_html(db: Session, data_root: Path = DATA_ROOT) -> tuple[int, int]:
    """Walks data_root and upserts one card_catalog row per card slot,
    matched first by its scan URL (so a corrected card number is updated in
    place), then by (set_code, card_number), plus one card_catalog_variants row
    per variant that slot's grid HTML shows (standard always, reverse/
    ball-pattern whenever present -- see _parse_grid/VERSION_ID_TO_VARIANT),
    each carrying its own scan URL(s) for image_scraper.py to download
    later. Pure local parsing, no network calls, no image downloads.
    Returns (sets_processed, cards_upserted)."""
    existing_rows = (
        db.query(models.CardCatalog)
        .options(selectinload(models.CardCatalog.variants))
        .all()
    )
    existing_by_key: dict[tuple[str, str], models.CardCatalog] = {
        (row.set_code, row.card_number): row for row in existing_rows
    }
    # source_url is the stable identity the DATA grid gives us for an already
    # imported standard scan. Strip its query string because CDN parameters
    # (such as ?class=hd) are presentation details, not card identity.
    existing_by_source_url: dict[str, models.CardCatalog] = {
        row.source_url.split("?", 1)[0]: row for row in existing_rows if row.source_url
    }

    sets_processed = 0
    cards_upserted = 0
    for series, set_code, set_dir in iter_data_sets(data_root):
        try:
            header = parse_set_header(set_dir, set_code)
        except FileNotFoundError:
            logger.warning(
                "html_import: missing header HTML for %s, skipping", set_code
            )
            continue
        slots = parse_set_cards(
            set_dir,
            set_code,
            use_grid_position_number=series == "Energies",
        )
        if not slots:
            logger.warning(
                "html_import: no card slots parsed for %s, skipping", set_code
            )
            continue

        for slot in slots:
            key = (set_code, slot.card_number)
            scan_url_key = (
                slot.scan_url_en.split("?", 1)[0] if slot.scan_url_en else None
            )
            row = existing_by_source_url.get(scan_url_key) if scan_url_key else None
            if row is None:
                candidate = existing_by_key.get(key)
                # A row with a different saved scan URL has a stale number;
                # do not overwrite it merely because its old number happens
                # to match this slot. Its own slot will find and repair it by
                # scan URL later in this same full refresh.
                if candidate is not None and (
                    not candidate.source_url
                    or not scan_url_key
                    or candidate.source_url.split("?", 1)[0] == scan_url_key
                ):
                    row = candidate
            if row is None:
                row = models.CardCatalog(
                    set_code=set_code,
                    card_number=slot.card_number,
                    # placeholder, overwritten below and unique-constrained
                    # only once the image is actually downloaded by
                    # scrape_images -- kept non-null here to satisfy the
                    # column's NOT NULL constraint in the interim.
                    image_path=_pending_image_path(
                        set_code, slot.card_number, slot.scan_url_en
                    ),
                )
                db.add(row)
                existing_by_key[key] = row

            old_key = (row.set_code, row.card_number)
            if old_key != key:
                logger.info(
                    "html_import: correcting %s card number %s -> %s from scan URL",
                    set_code,
                    row.card_number,
                    slot.card_number,
                )
                if existing_by_key.get(old_key) is row:
                    del existing_by_key[old_key]
                old_pending_path = f"__pending__/{row.set_code}/{row.card_number}"
                if row.image_path == old_pending_path:
                    # This row has no downloaded image to preserve, and its
                    # placeholder must follow the corrected number so it
                    # cannot collide with the genuine card at the old slot.
                    row.image_path = _pending_image_path(
                        set_code, slot.card_number, slot.scan_url_en
                    )
                row.card_number = slot.card_number
                existing_by_key[key] = row

            row.name = slot.name_en
            row.display_name = slot.name_fr or slot.name_en
            row.series = series
            row.set_name = header.set_name
            row.set_name_fr = header.set_name_fr
            row.rarity = slot.rarity
            row.supertype = slot.supertype
            row.card_count = header.card_count
            row.release_date = header.release_date
            if slot.scan_url_en:
                row.source_url = slot.scan_url_en
                existing_by_source_url[scan_url_key] = row

            existing_variants = {v.variant_type: v for v in row.variants}
            for variant_type, urls in slot.variants.items():
                variant_row = existing_variants.get(variant_type)
                if variant_row is None:
                    variant_row = models.CardCatalogVariant(variant_type=variant_type)
                    row.variants.append(variant_row)
                variant_row.source_url_en = urls["en"]
                variant_row.source_url_fr = urls["fr"]

            cards_upserted += 1

        sets_processed += 1
        db.flush()

    db.commit()
    logger.info(
        "html_import: processed %d set(s), upserted %d card(s)",
        sets_processed,
        cards_upserted,
    )
    return sets_processed, cards_upserted
