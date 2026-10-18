from unittest.mock import Mock

from domains.catalog.refresh import variant_icons


def test_supported_variants_have_source_url_mappings():
    sources = variant_icons.variant_icon_sources()
    assert len(sources) == len(variant_icons.html_import.VERSION_ID_TO_VARIANT) + 1
    assert sources["holo_cosmos.png"].endswith("versions/version_39.png")
    assert sources["standard.svg"].endswith("card_normale.svg")
    assert sources["reverse.svg"].endswith("card_reverse.svg")


def test_download_uses_saved_source_and_preserves_existing_files(tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    url = "https://pokecardex.b-cdn.net/assets/images/versions/version_39.png"
    (root / "grid.html").write_text(f'<img src="{url}">')
    monkeypatch.setattr(
        variant_icons, "variant_icon_sources", lambda: {"holo_cosmos.png": url}
    )
    download = Mock(return_value=True)
    monkeypatch.setattr(variant_icons, "_download", download)
    out = tmp_path / "data"
    assert variant_icons.download_variant_icons(out, root) == {
        "variant_icons_downloaded": 1,
        "variant_icons_unavailable": [],
    }
    download.assert_called_once_with(url, out / "variant-icons/holo_cosmos.png")
    dest = out / "variant-icons/holo_cosmos.png"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"original")
    assert variant_icons.download_variant_icons(out, root) == {
        "variant_icons_downloaded": 0,
        "variant_icons_unavailable": [],
    }
    assert download.call_count == 1
    assert dest.read_bytes() == b"original"


def test_removed_sources_are_skipped_but_cdn_failures_are_reported(
    tmp_path, monkeypatch
):
    url = "https://pokecardex.b-cdn.net/assets/images/card_normale.svg"
    monkeypatch.setattr(
        variant_icons, "variant_icon_sources", lambda: {"standard.svg": url}
    )
    download = Mock(return_value=False)
    monkeypatch.setattr(variant_icons, "_download", download)
    assert variant_icons.download_variant_icons(tmp_path / "out", tmp_path) == {
        "variant_icons_downloaded": 0,
        "variant_icons_unavailable": [],
    }
    download.assert_not_called()
    (tmp_path / "grid.html").write_text(f'<img src="{url}">')
    result = variant_icons.download_variant_icons(tmp_path / "out", tmp_path)
    assert result == {
        "variant_icons_downloaded": 0,
        "variant_icons_unavailable": ["standard.svg"],
    }
    assert not (tmp_path / "out/variant-icons/standard.svg").exists()
    variant_icons.download_variant_icons(tmp_path / "out", tmp_path)
    assert download.call_count == 2
