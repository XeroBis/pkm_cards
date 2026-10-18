import importlib.util
from pathlib import Path
from types import SimpleNamespace

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts/import_legacy_collection.py"
)
spec = importlib.util.spec_from_file_location("import_legacy_collection", SCRIPT_PATH)
legacy_import = importlib.util.module_from_spec(spec)
assert spec.loader
spec.loader.exec_module(legacy_import)


def _catalog_by_set_and_name(*rows):
    by_set_and_name = {}
    for row in rows:
        by_set_and_name.setdefault(
            (row.set_code.upper(), legacy_import._normalized_name(row.name)), []
        ).append(row)
    return by_set_and_name


def test_retired_sword_shield_energy_prints_use_their_dated_energies_rows():
    sword_shield = SimpleNamespace(set_code="Energies", name="Fire Energy (2020) /104")
    brilliant_stars = SimpleNamespace(
        set_code="Energies", name="Fire Energy (2022) /104"
    )
    by_set_and_name = _catalog_by_set_and_name(sword_shield, brilliant_stars)

    assert (
        legacy_import._resolve_catalog_card(
            {
                "set_code": "SWORD-SHIELD-ENERGY",
                "card_number": "0",
                "name": "Fire Energy",
            },
            {},
            {},
            by_set_and_name,
        )
        is sword_shield
    )
    assert (
        legacy_import._resolve_catalog_card(
            {"set_code": "BRILLIANT STARS", "card_number": "0", "name": "Fire Energy"},
            {},
            {},
            by_set_and_name,
        )
        is brilliant_stars
    )


def test_non_energy_brilliant_stars_entries_still_use_the_brs_alias():
    pikachu = SimpleNamespace(set_code="BRS", card_number="25", name="Pikachu")

    assert (
        legacy_import._resolve_catalog_card(
            {"set_code": "BRILLIANT STARS", "card_number": "25", "name": "Pikachu"},
            {("BRS", "25"): pikachu},
            {},
            _catalog_by_set_and_name(pikachu),
        )
        is pikachu
    )
