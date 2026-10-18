"""Parses a pasted decklist in either TCGplayer/PTCGL format or Cardmarket
format, matches each line against card_catalog, and renders the result back
out in the other format. See documentation/features.md's "Decklist
Converter".

TCGplayer/PTCGL format (also used by Pokemon TCG Live and Limitless deck
submissions): cards grouped under "Pokémon"/"Trainer"/"Energy" section
headers, one card per line as "<qty> <name> <SET_CODE> <card_number>", e.g.
"4 Charizard ex SVI 125". Matched by (set_code, card_number).

Cardmarket format: a flat list, one card per line as
"<qty>x <name> [Ability | Attack] (<SET_CODE>)", e.g. "2x Umbreon EX Moon Mirage
Onyx". Has no card number, so matched by name + exact set code, with legacy expansion-name support.

Whenever multiple same-name candidates remain after set narrowing -- most
commonly a bare "<qty>x <name>" with no expansion at all, since almost every
popular card has been reprinted, or several same-set prints the catalog
can't otherwise tell apart after ability/attack hints -- the most recently released
matching print is picked (sets with no release_date sort as oldest) rather
than leaving the line unmatched, with the lowest card_number as a final
tiebreaker. See _pick_most_recent_print().
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import func
from sqlalchemy.orm import Session

from domains.catalog.refresh.energy_names import canonical_energy_name
from domains.catalog.refresh.name_normalize import (
    PUNCTUATION_TO_STRIP,
    to_catalog_style,
)
from domains.shared import models


def _stripped_name_column():
    """card_catalog.name with the same punctuation to_catalog_style() strips
    in Python removed in SQL, so a pasted name typed without it (e.g. "Mr
    Mime", "Lillie's Determination" with a plain keyboard apostrophe) still
    matches the stored name (e.g. "Mr. Mime", "Lillie's Determination" with
    pkmncards.com's typographic apostrophe). Mirrors
    routers/catalog.py's _stripped_name_column()."""
    column = models.CardCatalog.name
    for char in PUNCTUATION_TO_STRIP.pattern.strip("[]"):
        column = func.replace(column, char, "")
    for symbol, word in (("♀", " Female"), ("♂", " Male")):
        column = func.replace(func.replace(column, f" {symbol}", word), symbol, word)
    return column


# A TCGplayer/PTCGL line: qty, name (possibly with punctuation), a 2-8 char
# set code, then a card number (digits, optionally with letters, e.g. promo
# numbers like "SWSH001" or "TG01").
_TCGPLAYER_LINE_RE = re.compile(
    r"^(?P<qty>\d+)\s+(?P<name>.+?)\s+(?P<set_code>[A-Za-z0-9]{2,8})\s+(?P<card_number>[A-Za-z0-9]+)$"
)
_TCGPLAYER_SECTION_RE = re.compile(
    r"^#{0,2}\s*(Pok[eé]mon|Trainer(?:\s+Cards)?|Energy)\b", re.IGNORECASE
)

# A Cardmarket line: qty + "x", then name, then optionally "[Ability1,
# Attack1, ...]" (Cardmarket's own disambiguator for same-named Pokemon
# prints within a set), then optionally "(Expansion)" -- Cardmarket's own
# decklist-to-wants importer rejects "Name Expansion" concatenated with no
# delimiter, so the expansion must be parenthesized.
_CARDMARKET_LINE_RE = re.compile(r"^(?P<qty>\d+)\s*[xX]\s+(?P<rest>.+)$")
_CARDMARKET_PAREN_RE = re.compile(
    r"^(?P<name>.+?)\s*(?:\[(?P<attacks>[^\]]+)\]\s*)?\((?P<set_name>[^)]+)\)\s*$"
)
_CARDMARKET_BRACKET_RE = re.compile(r"^(?P<name>.+?)\s*\[(?P<attacks>[^\]]+)\]\s*$")

# Verified Cardmarket product qualifiers for otherwise colliding 30C prints.
# The expected moves guard against applying a qualifier to different data.
_CARDMARKET_30C_IDENTIFIERS = {
    "10": (("Flame Tail",), ("Flame Tail", "30")),
    "20": (("Wormhole",), ("Wormhole", "30")),
    "23": (("Thunder Shock",), ("Thunder Shock", "30")),
    "24": (("Volt Tackle",), ("Volt Tackle", "30")),
    "25": (("Spark",), ("Spark", "30")),
    "39": (("Iron Tail",), ("Iron Tail", "30")),
    "62": (("Mach Bolt", "Electro Drift"), ("Mach Bolt", "Mach Bolt")),
    "65": (("Psychic",), ("Psychic", "30C")),
    "78": (("Splash",), ("Splash", "30")),
    "79": (("Stiffen",), ("Stiffen", "30")),
    "89": (("Pay Day",), ("Pay Day",)),
    "113": (("Pay Day",), ("Pay Day", "30")),
    "121": (("Elemental Blast",), ("Elemental Blast", "30")),
}

_CARDMARKET_NAME_OVERRIDES = {
    "CRI": {
        "Magnetic Metal Energy": "Magnetic [M] Energy",
        "Nitro Fire Energy": "Nitro [R] Energy",
        "Bubbly Water Energy": "Bubbly [W] Energy",
    },
    "POR": {
        "Telepathic Psychic Energy": "Telepathic [P] Energy",
        "Growing Grass Energy": "Growing [G] Energy",
    },
    "PBL": {
        "Shadowy Darkness Energy": "Shadowy D Energy",
        "Voltaic Lightning Energy": "Voltaic L Energy",
    },
}

_CARDMARKET_MOVE_OVERRIDES = {
    "PBL": {("Bone Sniper", "Blasting Wind"): ("Bone Snipe", "Blasting Wind")},
    "PFL": {
        ("Low Kick", "Jumping Shot"): ("Low Kick", "Jump Shot"),
        ("Voltaic Fist",): ("Voltage Fist",),
    },
    "BLK": {("Wild Lances",): ("Wild Lance",)},
    "PAF": {("Slow-Acting Syncope", "Mach Cross"): ("Slow-Acting Hold", "Mach Cross")},
    "PAR": {
        ("Powerful Cross", "Waterfall"): ("Power Cross", "Waterfall"),
        ("Exoskeleton", "Spinning Needles"): ("Exoskeleton", "Spinning Needle"),
        ("Crushing Blow", "Alloyed Hammer"): ("Knock Off", "Wild Press"),
    },
    "OBF": {("Headbang", "Crunch"): ("Headbutt", "Crunch")},
}


def _cardmarket_identifiers(
    set_code: str | None, card_number: str | None, moves: list[str]
) -> list[str]:
    replacement = _CARDMARKET_MOVE_OVERRIDES.get(set_code, {}).get(tuple(moves))
    if replacement:
        return list(replacement)
    if set_code == "30C":
        rule = _CARDMARKET_30C_IDENTIFIERS.get(
            _normalize_card_number(card_number or "")
        )
        if rule and tuple(moves) == rule[0]:
            return list(rule[1])
    return moves


@dataclass
class ConvertedEntry:
    quantity: int
    raw_line: str
    matched: bool
    name: str
    set_name: str | None = None
    set_code: str | None = None
    card_number: str | None = None
    image_path: str | None = None
    catalog_id: int | None = None
    supertype: str | None = None
    attacks: list[str] = field(default_factory=list)
    abilities: list[str] = field(default_factory=list)


def cardmarket_move_names(card: models.CardCatalog, language: str = "en") -> dict:
    """Cardmarket uses English move identifiers even with French card names."""
    details = (card.details or {}).get("en") or {}
    names = {}
    for kind in ("abilities", "attacks"):
        names[kind] = [
            move["name"].strip()
            for move in details.get(kind, [])
            if isinstance(move, dict)
            and isinstance(move.get("name"), str)
            and move["name"].strip()
        ]
    return names


def _clean_lines(text: str) -> list[str]:
    lines = []
    for raw in text.splitlines():
        line = raw.strip().lstrip("*").strip()
        if not line or line.lower().startswith("total") or line.startswith("*"):
            continue
        lines.append(line)
    return lines


def detect_format(text: str) -> str | None:
    """Returns "tcgplayer", "cardmarket", or None if the pasted text doesn't
    look like either format. Checked line-by-line so a few unmatched header
    lines don't derail detection."""
    tcgplayer_hits = 0
    cardmarket_hits = 0
    for line in _clean_lines(text):
        if _TCGPLAYER_SECTION_RE.match(line):
            continue
        if _CARDMARKET_LINE_RE.match(line):
            cardmarket_hits += 1
        elif _TCGPLAYER_LINE_RE.match(line):
            tcgplayer_hits += 1
    if tcgplayer_hits == 0 and cardmarket_hits == 0:
        return None
    return "cardmarket" if cardmarket_hits > tcgplayer_hits else "tcgplayer"


def _normalize_card_number(card_number: str) -> str:
    """card_catalog.card_number is zero-padded (e.g. "016", "095") for most
    sets, but pasted decklists commonly write it unpadded ("16", "95") --
    strip leading zeros on purely-numeric numbers so both sides compare
    equal; non-numeric numbers (promo codes like "SWSH001") are compared
    case-insensitively instead."""
    stripped = card_number.strip()
    return str(int(stripped)) if stripped.isdigit() else stripped.upper()


def _match_by_set_code_and_number(
    db: Session, set_code: str, card_number: str
) -> models.CardCatalog | None:
    candidates = (
        db.query(models.CardCatalog)
        .filter(models.CardCatalog.set_code.ilike(set_code))
        .all()
    )
    target = _normalize_card_number(card_number)
    for candidate in candidates:
        if _normalize_card_number(candidate.card_number) == target:
            return candidate
    return None


def _normalize_for_match(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _match_by_name_and_set_name(
    db: Session, name: str, set_name: str, bracket_names: list[str] | None = None
) -> models.CardCatalog | None:
    for aliases in _CARDMARKET_NAME_OVERRIDES.values():
        canonical_name = next(
            (
                canonical
                for canonical, product in aliases.items()
                if name.casefold() == product.casefold()
            ),
            None,
        )
        if canonical_name:
            name = canonical_name
            break
    name = name.replace("[F]", "♀").replace("[M]", "♂")
    candidates = (
        db.query(models.CardCatalog)
        .filter(_stripped_name_column().ilike(to_catalog_style(name)))
        .all()
    )
    if not candidates:
        return None
    code_matches = [
        candidate
        for candidate in candidates
        if candidate.set_code.casefold() == set_name.strip().casefold()
    ]
    if code_matches:
        candidates = code_matches
        set_name = ""
    if len(candidates) == 1:
        return candidates[0]

    normalized_set_name = _normalize_for_match(set_name)
    if normalized_set_name:
        set_matches = [
            candidate
            for candidate in candidates
            if _normalize_for_match(candidate.set_name)
            and (
                _normalize_for_match(candidate.set_name) in normalized_set_name
                or normalized_set_name in _normalize_for_match(candidate.set_name)
            )
        ]
    else:
        set_matches = candidates

    if not set_matches:
        return None
    if len(set_matches) == 1:
        return set_matches[0]

    if bracket_names:
        target = Counter(_normalize_for_match(name) for name in bracket_names)
        move_matches = []
        for candidate in set_matches:
            moves = cardmarket_move_names(candidate)
            available = Counter(
                _normalize_for_match(name)
                for name in _cardmarket_identifiers(
                    candidate.set_code,
                    candidate.card_number,
                    moves["abilities"] + moves["attacks"],
                )
            )
            if target <= available:
                move_matches.append(candidate)
        if move_matches:
            set_matches = move_matches
    return _pick_most_recent_print(set_matches)


def _card_number_sort_key(card_number: str) -> tuple:
    stripped = (card_number or "").strip()
    return (
        (1, 0, stripped.upper()) if not stripped.isdigit() else (0, int(stripped), "")
    )


def _pick_most_recent_print(
    candidates: list[models.CardCatalog],
) -> models.CardCatalog:
    """Cardmarket's own decklist format often has no way to distinguish
    which print of a same-named card is meant -- most commonly a bare
    "<qty>x <name>" pasted with no expansion at all, since almost every
    popular card has been reprinted many times, but also same-set reprints
    (e.g. a Pokemon ex's regular print and its same-set alternate-art
    reprint) that still tie after the bracket disambiguator. Rather than
    leave the line unmatched, pick the most recently released matching
    print (sets with no release_date -- pre-dating that field -- sort as
    oldest, so a dated print is always preferred), with the lowest
    card_number as a final tiebreaker among same-date candidates."""
    max_release_date = max(
        candidate.release_date or date.min for candidate in candidates
    )
    most_recent = [
        candidate
        for candidate in candidates
        if (candidate.release_date or date.min) == max_release_date
    ]
    return min(most_recent, key=lambda c: _card_number_sort_key(c.card_number))


def parse_tcgplayer(db: Session, text: str) -> list[ConvertedEntry]:
    entries: list[ConvertedEntry] = []
    for line in _clean_lines(text):
        if _TCGPLAYER_SECTION_RE.match(line):
            continue
        match = _TCGPLAYER_LINE_RE.match(line)
        if not match:
            continue
        qty = int(match.group("qty"))
        name = match.group("name").strip()
        set_code = match.group("set_code")
        card_number = match.group("card_number")

        catalog_row = _match_by_set_code_and_number(db, set_code, card_number)
        entries.append(_entry_from_match(qty, line, name, catalog_row))
    return entries


def parse_cardmarket(db: Session, text: str) -> list[ConvertedEntry]:
    entries: list[ConvertedEntry] = []
    for line in _clean_lines(text):
        match = _CARDMARKET_LINE_RE.match(line)
        if not match:
            continue
        qty = int(match.group("qty"))
        rest = match.group("rest").strip()

        catalog_row = _resolve_cardmarket_rest(db, rest)
        entries.append(_entry_from_match(qty, line, rest, catalog_row))
    return entries


_SET_CODE_SUFFIX_RE = re.compile(r"\s*\([A-Za-z0-9]+\)\s*$")


def clean_set_name(set_name: str) -> str:
    """card_catalog.set_name carries a trailing "(CODE)" for some sets (e.g.
    "Twilight Masquerade (TWM)") -- strip it for display/matching against
    Cardmarket, which expects just the plain expansion name. Public since
    routers/decks.py's deck-export-as-text also needs it when building
    entries directly from deck_cards rather than through parse_cardmarket/
    parse_tcgplayer."""
    return _SET_CODE_SUFFIX_RE.sub("", set_name).strip()


def _entry_from_match(
    qty: int, raw_line: str, fallback_name: str, catalog_row: models.CardCatalog | None
) -> ConvertedEntry:
    if catalog_row is None:
        return ConvertedEntry(
            quantity=qty, raw_line=raw_line, matched=False, name=fallback_name
        )
    return ConvertedEntry(
        quantity=qty,
        raw_line=raw_line,
        matched=True,
        name=catalog_row.name,
        set_name=clean_set_name(catalog_row.set_name),
        set_code=catalog_row.set_code,
        card_number=catalog_row.card_number,
        image_path=catalog_row.image_path,
        catalog_id=catalog_row.id,
        supertype=catalog_row.supertype,
        **cardmarket_move_names(catalog_row),
    )


def _parse_bracket_names(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    return [name.strip() for name in re.split(r"[,|]", raw) if name.strip()]


def _resolve_cardmarket_rest(db: Session, rest: str) -> models.CardCatalog | None:
    """Cardmarket's own decklist-to-wants importer expects "Name (Expansion)"
    -- try that first, with an optional "[Ability1, Attack1, ...]"
    disambiguator before the parens. Then tries the whole line as a
    set-less exact name match -- covers both a genuinely bare "<qty>x
    <name>" paste and a name that itself ends in a word like "ex"/"GX"/"V"
    that would otherwise get mistaken for a trailing set name below. Only
    once that fails does it fall back to splitting at word boundaries with
    no parentheses (older/looser pastes with a real, un-parenthesized
    expansion tacked on), trying the longest name (shortest trailing set)
    first, since card names are usually shorter than they'd need to be to
    fully eat the expansion words."""
    paren_match = _CARDMARKET_PAREN_RE.match(rest)
    if paren_match:
        catalog_row = _match_by_name_and_set_name(
            db,
            paren_match.group("name").strip(),
            paren_match.group("set_name").strip(),
            _parse_bracket_names(paren_match.group("attacks")),
        )
        if catalog_row:
            return catalog_row

    bracket_match = _CARDMARKET_BRACKET_RE.match(rest)
    if bracket_match:
        return _match_by_name_and_set_name(
            db,
            bracket_match.group("name").strip(),
            "",
            _parse_bracket_names(bracket_match.group("attacks")),
        )

    catalog_row = _match_by_name_and_set_name(db, rest, "")
    if catalog_row:
        return catalog_row

    words = rest.split()
    for split_at in range(len(words) - 1, 0, -1):
        name = " ".join(words[:split_at])
        set_name = " ".join(words[split_at:])
        catalog_row = _match_by_name_and_set_name(db, name, set_name)
        if catalog_row:
            return catalog_row
    return None


def render_tcgplayer(entries: list[ConvertedEntry]) -> str:
    groups: dict[str, list[ConvertedEntry]] = {
        "Pokémon": [],
        "Trainer": [],
        "Energy": [],
    }
    for entry in entries:
        groups.setdefault(entry.supertype or "Pokémon", []).append(entry)

    blocks = []
    for section, section_entries in groups.items():
        if not section_entries:
            continue
        total = sum(e.quantity for e in section_entries)
        lines = [f"{section} ({total})"]
        for entry in section_entries:
            set_code = entry.set_code or "???"
            card_number = entry.card_number or "?"
            lines.append(f"{entry.quantity} {entry.name} {set_code} {card_number}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


# card_catalog.name is canonicalized to "<Element> Energy" for basic Energy
# cards (see catalog_refresh/energy_names.py), which is also the only form
# Cardmarket's product catalog recognizes -- this is now a no-op for rows
# scraped since that normalization landed, kept as a safety net for any
# catalog row that predates a refresh.
def _cardmarket_display_name(entry: ConvertedEntry) -> str:
    name = canonical_energy_name(entry.name)
    name = _CARDMARKET_NAME_OVERRIDES.get(entry.set_code, {}).get(name, name)
    return re.sub(r"\s*♀", " [F]", re.sub(r"\s*♂", " [M]", name))


def render_cardmarket(entries: list[ConvertedEntry], include_sets: bool = True) -> str:
    lines = []
    for entry in entries:
        moves = _cardmarket_identifiers(
            entry.set_code, entry.card_number, entry.abilities + entry.attacks
        )
        bracket = (
            f" [{' | '.join(moves)}]"
            if moves and entry.supertype in {None, "Pokémon", "Pokemon"}
            else ""
        )
        set_identifier = entry.set_name
        set_suffix = f" ({set_identifier})" if include_sets and set_identifier else ""
        lines.append(
            f"{entry.quantity}x {_cardmarket_display_name(entry)}{bracket}{set_suffix}"
        )
    return "\n".join(lines)
