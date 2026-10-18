from unittest.mock import Mock

import pytest
from conftest import make_catalog_card

from domains.catalog.refresh import card_details


def test_main_sets_match_numbers_preserve_identity_and_skip_specials(
    db_session, tmp_path, monkeypatch
):
    card = make_catalog_card(
        db_session, set_name="Scarlet & Violet", set_code="SVI", card_number="001"
    )
    special = make_catalog_card(
        db_session, series="World Championships", set_name="Scarlet & Violet"
    )
    ambiguous = make_catalog_card(db_session, set_name="Duplicate")
    imported = make_catalog_card(
        db_session,
        set_name="Scarlet & Violet",
        card_number="002",
        details={"en": {"hp": 90}},
    )
    payloads = {
        ("en", "sets"): [
            {"id": "sv01", "name": "Scarlet & Violet"},
            {"id": "a", "name": "Duplicate"},
            {"id": "b", "name": "Duplicate"},
        ],
        ("en", "sets/sv01"): {"cards": [{"id": "sv01-001", "localId": "001"}]},
        ("en", "cards/sv01-001"): {
            "set": {"id": "sv01"},
            "localId": "001",
            "hp": 70,
            "attacks": [{"name": "Attack", "cost": ["Grass"], "damage": "20+"}],
        },
        ("fr", "cards/sv01-001"): None,
    }
    monkeypatch.setattr(
        card_details,
        "read_json",
        lambda session, cache, lang, resource: payloads[(lang, resource)],
    )
    old_identity = (card.id, card.name, card.image_path)
    progress = Mock()
    result = card_details.import_details(db_session, tmp_path, progress)
    db_session.refresh(card)
    assert (card.id, card.name, card.image_path) == old_identity
    assert card.details["en"]["attacks"][0]["damage"] == "20+"
    assert special.details is None and ambiguous.details is None
    db_session.refresh(imported)
    assert imported.details == {"en": {"hp": 90}}
    assert result == dict(matched=1, unmatched=1, skipped=2, failed=0, french_missing=1)
    progress.assert_called_with(4, 4)


def test_failed_download_preserves_details_and_can_retry(
    db_session, tmp_path, monkeypatch
):
    card = make_catalog_card(db_session, set_name="Base Set", card_number="1")

    def fetch(session, cache, lang, resource):
        if resource == "sets":
            return [{"id": "base1", "name": "Base Set"}]
        if resource == "sets/base1":
            return {"cards": [{"id": "base1-1", "localId": "1"}]}
        raise card_details.requests.Timeout("offline")

    monkeypatch.setattr(card_details, "read_json", fetch)
    result = card_details.import_details(db_session, tmp_path)
    db_session.refresh(card)
    assert result["failed"] == 1
    assert card.details is None


def test_snapshot_cache_avoids_network(tmp_path):
    session = Mock()
    session.get.return_value.status_code = 200
    session.get.return_value.json.return_value = {"localId": "1"}
    assert card_details.read_json(session, tmp_path, "en", "cards/base1-1") == {
        "localId": "1"
    }
    assert card_details.read_json(session, tmp_path, "en", "cards/base1-1") == {
        "localId": "1"
    }
    session.get.assert_called_once()


def test_identity_mismatch_never_overwrites_card(db_session, tmp_path, monkeypatch):
    card = make_catalog_card(db_session, set_name="Base Set", card_number="1")

    def fetch(session, cache, lang, resource):
        if resource == "sets":
            return [{"id": "base1", "name": "Base Set"}]
        if resource == "sets/base1":
            return {"cards": [{"id": "base1-1", "localId": "1"}]}
        return {"set": {"id": "wrong-set"}, "localId": "1", "hp": 100}

    monkeypatch.setattr(card_details, "read_json", fetch)
    result = card_details.import_details(db_session, tmp_path)
    db_session.refresh(card)
    assert result["failed"] == 1
    assert card.details is None


@pytest.mark.parametrize(
    "details",
    [{"en": {"hp": 40}}, {"fr": {"hp": 40}}, {"en": {"hp": 40}, "fr": {"hp": 40}}],
)
def test_existing_details_skip_all_tcgdex_reads(
    db_session, tmp_path, monkeypatch, details
):
    card = make_catalog_card(db_session, set_name="Base Set", details=details)
    read_json = Mock(side_effect=AssertionError("Saved details must not be checked"))
    monkeypatch.setattr(card_details, "read_json", read_json)
    progress = Mock()

    result = card_details.import_details(db_session, tmp_path, progress)

    db_session.refresh(card)
    assert card.details == details
    assert result == dict(matched=0, unmatched=0, skipped=1, failed=0, french_missing=0)
    read_json.assert_not_called()
    progress.assert_called_once_with(1, 1)
