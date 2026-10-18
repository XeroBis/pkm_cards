#!/usr/bin/env python3
"""Imports an old-format collection export (the JSON GET /api/cards/export
produced before the DATA/-driven catalog rewrite -- see
documentation/decisions.md's "DATA/-driven catalog import") into the
current, rebuilt catalog for one user.

The old export's own image_path no longer resolves against anything (the
whole backend/data/ layout changed), so matching is done by
``(set_code, card_number)`` after translating historical set-code aliases.
World Championships entries instead use the scan slot encoded in their old
card number. The retired Sword & Shield Energy pseudo-sets map to their
corresponding dated print in the rebuilt ``Energies`` set. A card that still
cannot be resolved is skipped and counted; it does not make the whole import
fail. Same
variant/quantity replace semantics as
POST /api/cards/import (routers/cards.py::import_collection): a variant's
quantity replaces whatever the target user already owns for that exact
(card, variant_type); variants not in a matched card's current
card_catalog_variants (e.g. a ball-pattern reverse that hasn't been
re-scraped yet) are skipped and counted too.

Run via:
    docker compose exec backend uv run python scripts/import_legacy_collection.py <path-to-old-export.json> <user_id-or-email>
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import SessionLocal  # noqa: E402
from domains.catalog.refresh.energy_names import (  # noqa: E402
    BASIC_ENERGY_NAMES,
    canonical_energy_name,
)
from domains.shared import (
    card_variants,  # noqa: E402
    models,  # noqa: E402
)

# The legacy API exported the Pokémon TCG Live set abbreviations, while the
# DATA/ folder retained the older folder codes for early Sword & Shield sets.
SET_CODE_ALIASES = {
    "SSH": "SWSH1",
    "RCL": "SWSH2",
    "DAA": "SWSH3",
    "VIV": "SWSH4",
    "BST": "SWSH5",
    "SHF": "SWSH45",
    "SWORD-SHIELD-PROMOS": "PRSWSH",
    "BRILLIANT STARS": "BRS",
}

# These were synthetic sets in the legacy catalog, both with card number 0.
# Their actual prints are retained in the rebuilt Energies grid under dated
# names.  Do not use the scan URL's numeric component here: Energies is
# catalogued by grid position, and its scan numbers are unrelated to those
# card_number values.
LEGACY_ENERGY_PRINT_YEARS = {
    "SWORD-SHIELD-ENERGY": "2020",
    "BRILLIANT STARS": "2022",
}

# Trainer/Galarian Gallery identifiers are not retained in DATA/'s canonical
# card_number field; these scan numbers identify their corresponding current
# rows without substituting a regular-print card from the same expansion.
GALLERY_SCAN_NUMBERS = {
    ("ASR", "TG15"): "231",
    ("CRZ", "GG11"): "171",
    ("CRZ", "GG15"): "175",
    ("LOR", "TG10"): "227",
}


def _resolve_user(db, user_ref: str) -> models.User | None:
    if user_ref.isdigit():
        return db.get(models.User, int(user_ref))
    return db.query(models.User).filter(models.User.email == user_ref).first()


def _normalized_number(card_number: str) -> str:
    """Zero-padding-insensitive card_number for matching -- the old export's
    numbering may not share the new DATA/-derived source's padding width
    (see catalog_refresh/html_import.py's own similar tolerance)."""
    return (card_number or "").lstrip("0") or "0"


def _legacy_set_code(set_code: str) -> str:
    return SET_CODE_ALIASES.get(set_code.upper(), set_code.upper())


def _scan_slot(image_path: str) -> str | None:
    """The first filename component of a rebuilt WDC image is its grid slot
    (e.g. ``56_123_cheryl...``). Legacy WC exports used that slot as their
    card number, whereas the rebuilt catalog correctly stores ``123``."""
    stem = Path(image_path).name.split("_", 1)[0]
    return _normalized_number(stem) if stem.isdigit() else None


def _normalized_name(name: str) -> str:
    """Comparison key for old names whose hyphen/apostrophe styling differs
    from the rebuilt DATA-derived catalog (e.g. ``Calyrex VMAX`` vs
    ``Calyrex-VMAX``)."""
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def _legacy_energy_target_name(legacy_set_code: str, name: str) -> str | None:
    """Return the rebuilt Energies name for a retired pseudo-set print.

    ``Brilliant Stars`` is also a real legacy set-code alias, so only its
    eight Basic Energy names take this branch; every other card remains a
    normal BRS lookup.
    """
    year = LEGACY_ENERGY_PRINT_YEARS.get(legacy_set_code)
    canonical_name = canonical_energy_name(name)
    if not year or canonical_name not in BASIC_ENERGY_NAMES:
        return None
    return f"{canonical_name} ({year}) /104"


def _resolve_catalog_card(
    item: dict,
    catalog_by_key: dict[tuple[str, str], models.CardCatalog],
    catalog_by_wdc_slot: dict[tuple[str, str], models.CardCatalog],
    catalog_by_set_and_name: dict[tuple[str, str], list[models.CardCatalog]],
) -> models.CardCatalog | None:
    legacy_set_code = (item.get("set_code") or "").upper()
    card_number = item.get("card_number") or ""

    energy_target_name = _legacy_energy_target_name(
        legacy_set_code, item.get("name") or ""
    )
    if energy_target_name:
        matches = catalog_by_set_and_name.get(
            ("ENERGIES", _normalized_name(energy_target_name)), []
        )
        return matches[0] if len(matches) == 1 else None

    set_code = _legacy_set_code(legacy_set_code)
    normalized_number = _normalized_number(card_number)
    if set_code.startswith("WC"):
        return catalog_by_wdc_slot.get((set_code, normalized_number))

    gallery_number = GALLERY_SCAN_NUMBERS.get((set_code, card_number.upper()))
    if gallery_number:
        return catalog_by_key.get((set_code, gallery_number))

    # Legacy promo numbers retain their SWSH prefix (e.g. SWSH154), while the
    # rebuilt PRSWSH catalog stores their numeric component.
    if set_code == "PRSWSH":
        suffix = re.search(r"(\d+)$", card_number)
        if suffix:
            normalized_number = _normalized_number(suffix.group(1))
    direct_match = catalog_by_key.get((set_code, normalized_number))
    if direct_match:
        return direct_match

    # Trainer/Galarian Gallery identifiers (e.g. TG15, GG11) are not
    # represented as independent DATA sets. Preserve them when their name has
    # exactly one same-set current print; leave ambiguous names unresolved.
    same_name_matches = catalog_by_set_and_name.get(
        (set_code, _normalized_name(item.get("name") or "")), []
    )
    return same_name_matches[0] if len(same_name_matches) == 1 else None


def main() -> int:
    if len(sys.argv) != 3:
        print(
            "Usage: uv run python scripts/import_legacy_collection.py "
            "<path-to-old-export.json> <user_id-or-email>"
        )
        return 1

    export_path = Path(sys.argv[1])
    user_ref = sys.argv[2]

    if not export_path.is_file():
        print(f"No such file: {export_path}")
        return 1

    data = json.loads(export_path.read_text(encoding="utf-8"))
    items = data.get("cards")
    if not isinstance(items, list):
        print("Export file has no 'cards' list")
        return 1

    # A previous version of this one-off importer mapped old generic Energy
    # rows to SVE #1-8. Process the export's real SVE rows last so re-running
    # the corrected importer restores their source quantities after that old
    # fallback, while current legacy Energy rows now land in Energies instead.
    items = sorted(items, key=lambda item: item.get("set_code") == "SVE")

    db = SessionLocal()
    try:
        user = _resolve_user(db, user_ref)
        if not user:
            print(f"No user matching {user_ref!r} -- run scripts/list_users.py first.")
            return 1

        catalog_by_key: dict[tuple[str, str], models.CardCatalog] = {}
        catalog_by_wdc_slot: dict[tuple[str, str], models.CardCatalog] = {}
        catalog_by_set_and_name: dict[tuple[str, str], list[models.CardCatalog]] = {}
        for row in db.query(models.CardCatalog).all():
            set_code = row.set_code.upper()
            catalog_by_key[(set_code, _normalized_number(row.card_number))] = row
            catalog_by_set_and_name.setdefault(
                (set_code, _normalized_name(row.name)), []
            ).append(row)
            if set_code.startswith("WC"):
                slot = _scan_slot(row.image_path)
                if slot:
                    catalog_by_wdc_slot[(set_code, slot)] = row

        imported_cards = 0
        imported_quantity = 0
        unresolved_cards: Counter[str] = Counter()
        skipped_variants = 0

        for item in items:
            card_number = item.get("card_number")
            variants = item.get("variants") or []
            if not item.get("set_code") or not card_number:
                continue

            catalog_card = _resolve_catalog_card(
                item, catalog_by_key, catalog_by_wdc_slot, catalog_by_set_and_name
            )
            if catalog_card is None:
                unresolved_cards[item["set_code"]] += 1
                continue

            valid_types = card_variants.valid_variant_types(db, catalog_card.id)
            card = (
                db.query(models.Card)
                .filter(
                    models.Card.user_id == user.id,
                    models.Card.catalog_id == catalog_card.id,
                )
                .first()
            )
            matched_any_variant = False
            for v in variants:
                variant_type = v.get("variant_type")
                quantity = v.get("quantity")
                if (
                    variant_type not in valid_types
                    or not isinstance(quantity, int)
                    or quantity < 1
                ):
                    skipped_variants += 1
                    continue

                if card is None:
                    card = models.Card(user_id=user.id, catalog_id=catalog_card.id)
                    db.add(card)
                    db.flush()

                vq = (
                    db.query(models.CardVariantQuantity)
                    .filter(
                        models.CardVariantQuantity.card_id == card.id,
                        models.CardVariantQuantity.variant_type == variant_type,
                    )
                    .first()
                )
                if vq:
                    vq.quantity = quantity
                else:
                    db.add(
                        models.CardVariantQuantity(
                            card_id=card.id,
                            variant_type=variant_type,
                            quantity=quantity,
                        )
                    )
                matched_any_variant = True
                imported_quantity += quantity

            if matched_any_variant:
                imported_cards += 1

        db.commit()

        print(f"Imported {imported_cards} card(s), {imported_quantity} total copies.")
        print(
            f"Skipped {sum(unresolved_cards.values())} unresolved card(s) across "
            f"{len(unresolved_cards)} source set(s): "
            f"{', '.join(f'{set_code} ({count})' for set_code, count in sorted(unresolved_cards.items())) or '(none)'}"
        )
        print(
            f"Skipped {skipped_variants} variant entr{'y' if skipped_variants == 1 else 'ies'} "
            "(unknown variant_type for the matched card, or invalid quantity)."
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
