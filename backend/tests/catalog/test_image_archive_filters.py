from pathlib import Path

import pytest

from domains.catalog.router import _archive_path_is_selected


@pytest.mark.parametrize(
    ("path", "selection", "expected"),
    [
        (
            "Scarlet & Violet/SVI/cards/001_bulbasaur_standard_EN.jpg",
            {"english": True, "standard": True},
            True,
        ),
        (
            "Scarlet & Violet/SVI/thumbnails/001_bulbasaur_standard_FR.jpg",
            {"french": True, "standard": True},
            True,
        ),
        (
            "Scarlet & Violet/SVI/cards/001_bulbasaur_reverse_EN.jpg",
            {"english": True, "variants": True},
            True,
        ),
        (
            "Scarlet & Violet/SVI/cards/001_bulbasaur_reverse_EN.jpg",
            {"english": True, "standard": True},
            False,
        ),
        (
            "Scarlet & Violet/SVI/SVI_logo_FR.png",
            {"french": True, "logos": True},
            True,
        ),
        (
            "Scarlet & Violet/SVI/SVI_logo_FR.png",
            {"english": True, "logos": True},
            False,
        ),
        (
            "Scarlet & Violet/SVI/SVI_symbol.png",
            {"english": True, "symbols": True},
            True,
        ),
        (
            "Scarlet & Violet/SVI/SVI_logo_EN.png",
            {"english": True, "symbols": True},
            False,
        ),
        (".gitkeep", {"english": True, "logos": True}, False),
    ],
)
def test_archive_path_filter(path, selection, expected):
    assert (
        _archive_path_is_selected(
            Path(path),
            french=selection.get("french", False),
            english=selection.get("english", False),
            standard=selection.get("standard", False),
            variants=selection.get("variants", False),
            logos=selection.get("logos", False),
            symbols=selection.get("symbols", False),
        )
        is expected
    )
