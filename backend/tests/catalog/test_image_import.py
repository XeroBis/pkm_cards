from domains.catalog.refresh.image_scraper import (
    image_path_for,
    use_energies_french_fallback,
)
from domains.catalog.router import _link_imported_images


def test_image_import_links_pending_standard_and_variant_paths(db_session, tmp_path):
    from conftest import make_catalog_card

    catalog_card = make_catalog_card(
        db_session,
        name="Bulbasaur",
        series="Scarlet & Violet",
        set_code="SVI",
        card_number="001",
        image_path="__pending__/SVI/1_001",
        source_url="https://example.test/sets/SVI/US/1.jpg",
    )
    standard, reverse = catalog_card.variants
    standard.source_url_en = "https://example.test/sets/SVI/US/1.jpg"
    standard.source_url_fr = "https://example.test/sets/SVI/FR/1.jpg"
    reverse.source_url_en = "https://example.test/sets/SVI/US/1-reverse.jpg"
    reverse.source_url_fr = "https://example.test/sets/SVI/FR/1-reverse.jpg"
    db_session.commit()

    expected = (
        (standard.source_url_en, "standard", "en"),
        (standard.source_url_fr, "standard", "fr"),
        (reverse.source_url_en, "reverse", "en"),
        (reverse.source_url_fr, "reverse", "fr"),
    )
    for source_url, variant_type, language in expected:
        path = image_path_for(
            catalog_card, tmp_path, source_url, variant_type, language
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"image")

    progress = []
    assert (
        _link_imported_images(
            db_session,
            tmp_path,
            on_progress=lambda done, total: progress.append((done, total)),
        )
        == 4
    )
    assert progress == [(0, 1), (1, 1)]
    db_session.refresh(catalog_card)
    db_session.refresh(reverse)

    assert catalog_card.image_path == (
        "Scarlet & Violet/SVI/cards/001_bulbasaur_standard_EN.jpg"
    )
    assert catalog_card.image_path_fr == (
        "Scarlet & Violet/SVI/cards/001_bulbasaur_standard_FR.jpg"
    )
    assert reverse.image_path_us == (
        "Scarlet & Violet/SVI/cards/001_bulbasaur_reverse_EN.jpg"
    )
    assert reverse.image_path_fr == (
        "Scarlet & Violet/SVI/cards/001_bulbasaur_reverse_FR.jpg"
    )


def test_energies_uses_french_standard_scan_when_english_is_unavailable(db_session):
    from conftest import make_catalog_card

    catalog_card = make_catalog_card(
        db_session,
        series="Energies",
        set_code="Energies",
        image_path="__pending__/Energies/1_1",
        image_path_fr="Energies/Energies/cards/1_grass_energy_standard_FR.jpg",
    )

    assert use_energies_french_fallback(catalog_card)
    assert catalog_card.image_path == catalog_card.image_path_fr


def test_image_import_reports_processing_and_completion(
    client, db_session, tmp_path, monkeypatch
):
    import io
    import zipfile

    from domains.catalog import router
    from domains.catalog.refresh import step_progress
    from domains.shared import models

    db_session.add(models.User(id=1, email="dev@localhost", is_admin=True))
    db_session.commit()
    monkeypatch.setattr(router, "DATA_DIR", tmp_path)
    states = []

    def reload(db, data_dir, on_progress):
        states.append(step_progress.get_state("import_images"))
        on_progress(1, 2)
        states.append(step_progress.get_state("import_images"))

    monkeypatch.setattr(router.clip_embed, "reload", reload)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Series/SET/cards/001_test_standard_EN.jpg", b"image")
    response = client.post(
        "/api/catalog/import/images",
        files={"archive": ("images.zip", archive.getvalue(), "application/zip")},
    )
    assert response.status_code == 200
    assert states[0]["step"] == "reload"
    assert states[0]["percent"] == 75
    assert states[1]["sub_done"] == 1
    assert states[1]["sub_total"] == 2
    assert states[1]["percent"] == 88
    status = client.get("/api/catalog/import/images/status").json()
    assert status["status"] == "done"
    assert status["percent"] == 100
    assert status["result"] == {"copied": 1, "skipped": 0, "linked": 0}
    assert not step_progress.is_running("import_images")


def test_invalid_image_archive_releases_progress_lock(client, db_session):
    from domains.catalog.refresh import step_progress
    from domains.shared import models

    db_session.add(models.User(id=1, email="dev@localhost", is_admin=True))
    db_session.commit()
    response = client.post(
        "/api/catalog/import/images",
        files={"archive": ("images.zip", b"invalid", "application/zip")},
    )
    assert response.status_code == 400
    assert step_progress.get_state("import_images")["status"] == "error"
    assert not step_progress.is_running("import_images")
