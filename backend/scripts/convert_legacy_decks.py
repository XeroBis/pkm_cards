#!/usr/bin/env python3
"""Convert a pre-DATA-rewrite ``decks.json`` bundle to the current format.

Legacy bundles have the same deck/card structure, but their ``image_path``
values refer to the retired asset layout. The current deck importer matches
cards by the rebuilt catalog's ``image_path``, so this script resolves every
card (and every upgrade-draft entry) with the same identity rules as
``import_legacy_collection.py`` and writes a ready-to-import bundle.

Run via:
    docker compose exec backend uv run python scripts/convert_legacy_decks.py \
        <old-decks.json> <new-decks.json>
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from import_legacy_collection import (
    _normalized_name,
    _normalized_number,
    _resolve_catalog_card,
    _scan_slot,
)

from core.database import SessionLocal
from domains.shared import models


def _catalog_indexes(db):
    by_key: dict[tuple[str, str], models.CardCatalog] = {}
    by_wdc_slot: dict[tuple[str, str], models.CardCatalog] = {}
    by_set_and_name: dict[tuple[str, str], list[models.CardCatalog]] = defaultdict(list)
    for row in db.query(models.CardCatalog).all():
        set_code = row.set_code.upper()
        by_key[(set_code, _normalized_number(row.card_number))] = row
        by_set_and_name[(set_code, _normalized_name(row.name))].append(row)
        if set_code.startswith("WC"):
            slot = _scan_slot(row.image_path)
            if slot:
                by_wdc_slot[(set_code, slot)] = row
    return by_key, by_wdc_slot, by_set_and_name


def _entries(deck: dict):
    yield from deck.get("cards", [])
    for draft in deck.get("drafts", []):
        yield from draft.get("entries", [])


def main() -> int:
    if len(sys.argv) != 3:
        print(
            "Usage: uv run python scripts/convert_legacy_decks.py "
            "<old-decks.json> <new-decks.json>"
        )
        return 1

    source_path = Path(sys.argv[1])
    output_path = Path(sys.argv[2])
    if not source_path.is_file():
        print(f"No such file: {source_path}")
        return 1

    data = json.loads(source_path.read_text(encoding="utf-8"))
    decks = data.get("decks")
    if not isinstance(decks, list):
        print("Export file has no 'decks' list")
        return 1

    db = SessionLocal()
    try:
        indexes = _catalog_indexes(db)
        unresolved: list[str] = []
        converted = 0
        for deck in decks:
            name = deck.get("name", "(unnamed deck)")
            for entry in _entries(deck):
                catalog_card = _resolve_catalog_card(entry, *indexes)
                if catalog_card is None:
                    unresolved.append(
                        f'{name}: {entry.get("name", "(unnamed card)")} '
                        f'({entry.get("set_code", "?")} '
                        f'{entry.get("card_number", "?")})'
                    )
                    continue
                entry.update(
                    name=catalog_card.name,
                    set_name=catalog_card.set_name,
                    set_code=catalog_card.set_code,
                    card_number=catalog_card.card_number,
                    image_path=catalog_card.image_path,
                )
                converted += 1

        if unresolved:
            print("Conversion stopped; no output was written. Unresolved entries:")
            print(*unresolved, sep="\n")
            return 1

        output_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"Converted {converted} entries across {len(decks)} deck(s) to {output_path}"
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
