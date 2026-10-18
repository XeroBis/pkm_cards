import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from domains.catalog.refresh.html_import import (
    VERSION_ID_TO_VARIANT,
    _parse_grid,
    _pending_image_path,
    parse_set_cards,
)
from domains.catalog.refresh.image_scraper import _filename_stem
from domains.shared.variant_order import ALL_VARIANT_TYPES


@pytest.mark.parametrize("version_id,variant_type", VERSION_ID_TO_VARIANT.items())
def test_parse_grid_keeps_special_prints_with_their_standard_card(
    tmp_path, version_id, variant_type
):
    grid = tmp_path / "TEST_en.html"
    grid.write_text(
        '<img alt="Pikachu 001/100" '
        'src="https://pokecardex-scans.b-cdn.net/sets/TEST/US/1.jpg">'
        '<img alt="Pikachu 001/100" '
        f'src="https://pokecardex-scans.b-cdn.net/sets/TEST/US/{version_id}/1.jpg">'
    )
    slots = _parse_grid(grid)
    assert len(slots) == 1
    assert slots[0][:2] == ("Pikachu", "1")
    assert set(slots[0][2]) == {"standard", variant_type}
    assert f"/US/{version_id}/1.jpg" in slots[0][2][variant_type]


def test_every_saved_html_scan_version_is_supported():
    data_root = Path(__file__).parents[3] / "DATA"
    observed = set()
    for path in data_root.rglob("*.html"):
        observed.update(
            int(version_id)
            for version_id in re.findall(
                r"/sets/[^/]+/(?:FR|US)/(\d+)/\d+\.jpg", path.read_text()
            )
        )
    assert observed <= VERSION_ID_TO_VARIANT.keys()
    assert set(VERSION_ID_TO_VARIANT.values()) <= set(ALL_VARIANT_TYPES)


def test_print_types_have_matching_frontend_labels_badges_and_icons():
    root = Path(__file__).parents[3]
    source = (root / "frontend/src/app/models/card.model.ts").read_text()
    for constant in ("VARIANT_LABELS", "VARIANT_BADGES"):
        block = source.split(f"export const {constant}", 1)[1].split("};", 1)[0]
        keys = re.findall(r"^  '?([a-z0-9_]+)'?:", block, re.MULTILINE)
        assert keys == list(ALL_VARIANT_TYPES)
    for variant_type in ALL_VARIANT_TYPES:
        assert (root / f"frontend/public/variant-icons/{variant_type}.svg").is_file()


def test_asc_holo_cosmos_preserves_language_specific_availability():
    set_dir = Path(__file__).parents[3] / "DATA" / "Mega Evolution" / "ASC"
    cards = parse_set_cards(set_dir, "ASC")
    cosmos = [card for card in cards if "holo_cosmos" in card.variants]
    assert sum(bool(card.variants["holo_cosmos"]["en"]) for card in cosmos) == 8
    assert sum(bool(card.variants["holo_cosmos"]["fr"]) for card in cosmos) == 7
    mimikyu = next(card for card in cosmos if card.card_number == "97")
    assert "/US/39/97.jpg" in mimikyu.variants["holo_cosmos"]["en"]
    assert mimikyu.variants["holo_cosmos"]["fr"] is None


def test_parse_set_cards_uses_scan_url_number_not_alt_text():
    """30C's Dracaufeu alt claims 4/102, while its scan URL is card 160."""
    set_dir = Path(__file__).parents[3] / "DATA" / "Mega Evolution" / "30C"

    cards = parse_set_cards(set_dir, "30C")

    dracaufeu = next(card for card in cards if card.name_fr == "Dracaufeu")
    assert dracaufeu.card_number == "160"


def test_parse_world_championship_cards_uses_scan_url_number_not_alt_text():
    """WDC alt text carries the card's number in its *original* set, not its
    WDC grid slot -- card_number is the scan URL's slot number instead."""
    set_dir = Path(__file__).parents[3] / "DATA" / "World Championships" / "WC23"

    cards = parse_set_cards(set_dir, "WC23")

    genesect = next(card for card in cards if card.name_en == "Genesect-V")
    assert genesect.card_number == "3"


def test_parse_energies_cards_uses_html_grid_order_not_alt_or_scan_number():
    """The dedicated Energies grid has no alt IDs and non-sequential CDN IDs."""
    set_dir = Path(__file__).parents[3] / "DATA" / "Energies" / "Energies"

    cards = parse_set_cards(set_dir, "Energies", use_grid_position_number=True)

    assert [(card.card_number, card.name_en) for card in cards[:3]] == [
        ("1", "Grass Energy"),
        ("2", "Fire Energy"),
        ("3", "Water Energy"),
    ]
    # The first scan is 83.jpg, demonstrating that source filenames are not
    # the dedicated set's ordering numbers.
    assert cards[0].scan_url_en.endswith("/83.jpg?class=hd")
    assert cards[-1].card_number == str(len(cards))


def test_pending_image_paths_disambiguate_repeated_wdc_card_numbers():
    assert (
        _pending_image_path(
            "WC22", "123", "https://pokecardex-scans.b-cdn.net/sets/WC22/US/1.jpg"
        )
        == "__pending__/WC22/1_123"
    )


def test_wdc_final_image_filenames_include_the_unique_scan_slot():
    row = SimpleNamespace(
        series="World Championships", card_number="123", name="Cheryl"
    )
    assert (
        _filename_stem(
            row, "https://pokecardex-scans.b-cdn.net/sets/WC22/US/56.jpg", "standard"
        )
        == "56_123_cheryl_standard"
    )
    assert (
        _pending_image_path(
            "WC22", "123", "https://pokecardex-scans.b-cdn.net/sets/WC22/US/56.jpg"
        )
        == "__pending__/WC22/56_123"
    )
