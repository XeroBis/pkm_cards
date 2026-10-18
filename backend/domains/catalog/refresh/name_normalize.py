"""Shared name-normalization rules for matching plain-typed search terms
against card_catalog.name, and for building filesystem-safe filenames from
card names.

Used by routers/catalog.py's catalog search and catalog_refresh/html_import.py
(image filenames).

card_catalog.name keeps its real punctuation and gender symbols as scraped
(e.g. "Lillie's Determination", "Nidoran♀") -- to_catalog_style() converts a
name to the same plain-text style (gender symbols spelled out, punctuation
stripped) so it can be matched against a card name after that same
normalization is applied on the card_catalog.name side too (see
routers/catalog.py's _stripped_name_column()).
"""

import re
import unicodedata

GENDER_SYMBOLS = {"♀": " Female", "♂": " Male"}
PUNCTUATION_TO_STRIP = re.compile(r"[’'.:]")


def to_catalog_style(name: str) -> str:
    for symbol, word in GENDER_SYMBOLS.items():
        name = name.replace(symbol, word)
    name = PUNCTUATION_TO_STRIP.sub("", name)
    return re.sub(r"\s+", " ", name).strip()


def normalize(text: str) -> str:
    catalog_style = to_catalog_style(text)
    stripped = unicodedata.normalize("NFKD", catalog_style)
    without_accents = "".join(c for c in stripped if not unicodedata.combining(c))
    return without_accents.lower()


def slugify(name: str) -> str:
    """Filesystem-safe lowercase, underscore-separated slug for filenames
    (e.g. "Mr. Mime" -> "mr_mime", "Nidoran♀" -> "nidoran_female")."""
    normalized = normalize(name)
    return re.sub(r"[^a-z0-9]+", "_", normalized).strip("_") or "card"
