import json
from datetime import date

import pytest

from domains.shared import models
from tests.conftest import make_catalog_card, make_deck, make_owned_card


def test_list_cards_empty(client):
    resp = client.get("/api/cards")
    assert resp.status_code == 200
    assert resp.json() == []


def test_missing_intervals_keep_unselected_rarity_ids(client, db_session):
    """A rarity filter must not hide an ID merely because its unselected
    rarity is owned; only selected rarities are removed by ownership."""
    make_catalog_card(db_session, set_code="BULK", card_number="1", rarity="Common")
    rare = make_catalog_card(
        db_session, set_code="BULK", card_number="2", rarity="Rare"
    )
    make_catalog_card(db_session, set_code="BULK", card_number="3", rarity="Common")
    client.post("/api/cards", json={"catalog_id": rare.id, "quantity": 1})

    response = client.get("/api/catalog/missing-intervals?rarity=Common")

    assert response.status_code == 200
    assert response.json()[0]["intervals"] == [{"start_number": 1, "end_number": 3}]


def test_missing_intervals_do_not_show_unselected_rarity_ids_alone(client, db_session):
    """An unselected rarity can bridge selected missing numbers, but never
    creates a set row when no selected-rarity card is missing."""
    common = make_catalog_card(
        db_session, set_code="BRIDGE", card_number="1", rarity="Common"
    )
    rare = make_catalog_card(
        db_session, set_code="BRIDGE", card_number="2", rarity="Rare"
    )
    client.post("/api/cards", json={"catalog_id": rare.id, "quantity": 1})

    client.post("/api/cards", json={"catalog_id": common.id, "quantity": 1})
    response = client.get("/api/catalog/missing-intervals?rarity=Common")

    assert response.status_code == 200
    assert response.json() == []


def test_missing_intervals_reverse_filter_checks_plain_reverse_only(client, db_session):
    """Ball-pattern ownership must not stand in for the plain Reverse print,
    and a missing ball pattern must not keep an owned Reverse in the list."""
    # Provision the dev user before creating owned rows directly.
    client.get("/api/cards")
    reverse_owned = make_catalog_card(
        db_session, set_code="VARIANT", card_number="1", rarity="Common"
    )
    reverse_missing = make_catalog_card(
        db_session, set_code="VARIANT", card_number="2", rarity="Common"
    )
    for catalog_card in (reverse_owned, reverse_missing):
        db_session.add(
            models.CardCatalogVariant(
                card_catalog_id=catalog_card.id, variant_type="reverse_pokeball"
            )
        )
    db_session.commit()

    # Reverse #1 is owned but its Poké Ball printing is not. #2 has Standard
    # and Poké Ball copies but lacks plain Reverse.
    make_owned_card(db_session, 1, reverse_owned.id, quantity=1, variant_type="reverse")
    missing_card = make_owned_card(
        db_session, 1, reverse_missing.id, quantity=1, variant_type="standard"
    )
    db_session.add(
        models.CardVariantQuantity(
            card_id=missing_card.id, variant_type="reverse_pokeball", quantity=1
        )
    )
    db_session.commit()

    response = client.get("/api/catalog/missing-intervals?rarity=Common&reverse=true")

    assert response.status_code == 200
    assert response.json()[0]["intervals"] == [{"start_number": 2, "end_number": 2}]


@pytest.mark.parametrize("variant_type", ["holo_cosmos", "non_holo", "stamp_gamestop"])
def test_special_print_ownership_and_missing_intervals(
    client, db_session, variant_type
):
    catalog_card = make_catalog_card(
        db_session, set_code="SPECIAL", card_number="1", rarity="Common"
    )
    other = make_catalog_card(
        db_session, set_code="SPECIAL", card_number="2", rarity="Common"
    )
    db_session.add(
        models.CardCatalogVariant(
            card_catalog_id=catalog_card.id, variant_type=variant_type
        )
    )
    db_session.commit()
    # Another owned print does not satisfy this print's missing-card filter.
    client.post("/api/cards", json={"catalog_id": catalog_card.id, "quantity": 1})
    response = client.get(
        "/api/catalog/missing-intervals", params={"variant_type": variant_type}
    )
    assert response.status_code == 200
    assert response.json()[0]["missing_numbers"] == [1]
    # A card without this catalog print still rejects ownership of it.
    response = client.post(
        "/api/cards",
        json={"catalog_id": other.id, "quantity": 1, "variant_type": variant_type},
    )
    assert response.status_code == 400
    response = client.post(
        "/api/cards",
        json={
            "catalog_id": catalog_card.id,
            "quantity": 2,
            "variant_type": variant_type,
        },
    )
    assert response.status_code == 201
    assert response.json()["quantity"] == 3
    assert any(
        variant["variant_type"] == variant_type and variant["quantity"] == 2
        for variant in response.json()["variants"]
    )
    response = client.get(
        "/api/catalog/missing-intervals", params={"variant_type": variant_type}
    )
    assert response.status_code == 200
    assert response.json() == []


def test_card_names_follow_the_viewer_language(client, db_session, monkeypatch):
    """Display APIs resolve the same French/English choice as card scans.

    REQUIRE_AUTH is off in tests (see conftest.py), so get_current_user
    always provisions the dev user with auth.DEV_USER_LANGUAGE rather than
    reading `x-user-language` off the request (see auth.py::get_current_user)
    -- the header only matters when vps-edge is in front. Simulate the
    language switch by patching that constant instead of the header.
    """
    monkeypatch.setattr("core.auth.DEV_USER_LANGUAGE", "fr")
    catalog_card = make_catalog_card(
        db_session,
        name="Charizard",
        display_name="Dracaufeu",
        set_name="Scarlet & Violet",
        set_name_fr="Écarlate et Violet",
        series="Scarlet & Violet",
    )

    client.post("/api/cards", json={"catalog_id": catalog_card.id, "quantity": 1})

    catalog = client.get("/api/catalog")
    assert catalog.status_code == 200
    assert catalog.json()["items"][0]["name"] == "Dracaufeu"
    assert catalog.json()["items"][0]["set_name"] == "Écarlate et Violet"

    sets = client.get("/api/catalog/sets")
    assert sets.status_code == 200
    assert sets.json()[0]["set_name"] == "Écarlate et Violet"
    assert sets.json()[0]["series_display_name"] == "Écarlate et Violet"

    collection = client.get("/api/cards")
    assert collection.status_code == 200
    assert collection.json()[0]["name"] == "Dracaufeu"
    assert collection.json()[0]["set_name"] == "Écarlate et Violet"

    monkeypatch.setattr("core.auth.DEV_USER_LANGUAGE", "en")
    english_catalog = client.get("/api/catalog")
    assert english_catalog.json()["items"][0]["name"] == "Charizard"
    assert english_catalog.json()["items"][0]["set_name"] == "Scarlet & Violet"


def test_wdc_sets_follow_scarlet_and_violet_sets(client, db_session):
    """The set picker and Sets page consume this endpoint's shared order."""
    make_catalog_card(
        db_session,
        set_code="SVI",
        set_name="Scarlet & Violet",
        series="Scarlet & Violet",
        release_date=date(2023, 3, 31),
    )
    make_catalog_card(
        db_session,
        set_code="WC25",
        set_name="World Championships 2025",
        series="World Championships",
        release_date=date(2025, 8, 15),
    )

    sets = client.get("/api/catalog/sets")

    assert sets.status_code == 200
    assert [item["set_code"] for item in sets.json()] == ["SVI", "WC25"]


def test_deck_has_wdc_cards_flag_tracks_wdc_set_membership(client, db_session):
    """decks.has_wdc_cards is recomputed whenever a deck's cards change -- see
    documentation/data-model.md's `decks.has_wdc_cards`. True only while the
    deck actually holds a card from a `series = "World Championships"` set."""
    regular_card = make_catalog_card(db_session)
    wdc_card = make_catalog_card(db_session, series="World Championships")
    seed_deck = make_deck(db_session)  # provisions the dev user's `users` row
    owned_regular = make_owned_card(
        db_session, seed_deck.user_id, regular_card.id, quantity=2
    )
    owned_wdc = make_owned_card(db_session, seed_deck.user_id, wdc_card.id, quantity=2)

    resp = client.post("/api/decks", json={"name": "Test Deck", "deck_type": "normal"})
    deck_id = resp.json()["id"]
    assert resp.json()["has_wdc_cards"] is False

    resp = client.post(
        f"/api/decks/{deck_id}/cards",
        json={"card_id": owned_regular.id, "quantity_in_deck": 1},
    )
    assert resp.status_code == 201
    deck = client.get(f"/api/decks/{deck_id}").json()
    assert deck["has_wdc_cards"] is False

    resp = client.post(
        f"/api/decks/{deck_id}/cards",
        json={"card_id": owned_wdc.id, "quantity_in_deck": 1},
    )
    assert resp.status_code == 201
    deck = client.get(f"/api/decks/{deck_id}").json()
    assert deck["has_wdc_cards"] is True

    wdc_deck_card = next(c for c in deck["cards"] if c["card_id"] == owned_wdc.id)
    client.delete(
        f"/api/decks/{deck_id}/cards/{owned_wdc.id}",
        params={"variant_type": wdc_deck_card["variant_type"]},
    )
    deck = client.get(f"/api/decks/{deck_id}").json()
    assert deck["has_wdc_cards"] is False


def test_add_card_creates_new(client, db_session):
    catalog_card = make_catalog_card(db_session)
    resp = client.post(
        "/api/cards", json={"catalog_id": catalog_card.id, "quantity": 3}
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["catalog_id"] == catalog_card.id
    assert body["quantity"] == 3
    assert body["allocated"] == 0
    assert body["available"] == 3
    assert body["decks"] == []


def test_add_card_increments_existing(client, db_session):
    catalog_card = make_catalog_card(db_session)
    client.post("/api/cards", json={"catalog_id": catalog_card.id, "quantity": 2})
    resp = client.post(
        "/api/cards", json={"catalog_id": catalog_card.id, "quantity": 5}
    )
    assert resp.status_code == 201
    assert resp.json()["quantity"] == 7

    cards = (
        db_session.query(models.Card)
        .filter(models.Card.catalog_id == catalog_card.id)
        .all()
    )
    assert len(cards) == 1


def test_add_card_unknown_variant_type_rejected(client, db_session):
    catalog_card = make_catalog_card(db_session)
    resp = client.post(
        "/api/cards",
        json={
            "catalog_id": catalog_card.id,
            "variant_type": "reverse_masterball",
            "quantity": 1,
        },
    )
    assert resp.status_code == 400


def test_add_card_unknown_catalog_id_404(client):
    resp = client.post("/api/cards", json={"catalog_id": 999999, "quantity": 1})
    assert resp.status_code == 404


def test_list_cards_batches_allocated_and_decks_per_card(client, db_session):
    """Regression test for the _to_cards_out batching refactor
    (routers/cards.py) -- each card's `allocated`/`available`/`decks` must
    reflect only that card's own deck_cards rows, not another card's or
    another deck's."""
    catalog_a = make_catalog_card(db_session)
    catalog_b = make_catalog_card(db_session)

    resp = client.post("/api/cards", json={"catalog_id": catalog_a.id, "quantity": 10})
    card_a_id = resp.json()["id"]
    resp = client.post("/api/cards", json={"catalog_id": catalog_b.id, "quantity": 4})
    card_b_id = resp.json()["id"]

    deck1 = make_deck(db_session)
    deck2 = make_deck(db_session)
    db_session.add_all(
        [
            models.DeckCard(deck_id=deck1.id, card_id=card_a_id, quantity_in_deck=2),
            models.DeckCard(deck_id=deck2.id, card_id=card_a_id, quantity_in_deck=3),
            models.DeckCard(deck_id=deck1.id, card_id=card_b_id, quantity_in_deck=1),
        ]
    )
    db_session.commit()

    resp = client.get("/api/cards")
    assert resp.status_code == 200
    by_id = {c["id"]: c for c in resp.json()}

    assert by_id[card_a_id]["allocated"] == 5
    assert by_id[card_a_id]["allocated_variants"] == {"standard": 5}
    assert by_id[card_a_id]["available"] == 5
    assert {
        (d["deck_id"], d["quantity_in_deck"]) for d in by_id[card_a_id]["decks"]
    } == {
        (deck1.id, 2),
        (deck2.id, 3),
    }

    assert by_id[card_b_id]["allocated"] == 1
    assert by_id[card_b_id]["allocated_variants"] == {"standard": 1}
    assert by_id[card_b_id]["available"] == 3
    assert [
        (d["deck_id"], d["quantity_in_deck"]) for d in by_id[card_b_id]["decks"]
    ] == [(deck1.id, 1)]


def test_list_cards_reports_allocations_for_each_print(client, db_session):
    catalog = make_catalog_card(db_session, set_code="TWM", card_number="128")
    owned = make_owned_card(db_session, 1, catalog.id, quantity=4)
    db_session.add(
        models.CardVariantQuantity(card_id=owned.id, variant_type="reverse", quantity=1)
    )
    deck = make_deck(db_session)
    db_session.add(
        models.DeckCard(
            deck_id=deck.id,
            card_id=owned.id,
            variant_type="standard",
            quantity_in_deck=4,
        )
    )
    db_session.commit()

    card = client.get("/api/cards", params={"set_code": "TWM"}).json()[0]
    assert card["allocated"] == 4
    assert card["allocated_variants"] == {"standard": 4}
    assert card["available"] == 1


def test_list_cards_only_returns_current_user_cards(client, db_session, other_user):
    catalog_card = make_catalog_card(db_session)
    make_owned_card(db_session, other_user.id, catalog_card.id, quantity=9)

    resp = client.get("/api/cards")
    assert resp.status_code == 200
    assert resp.json() == []


def test_get_card_not_found_for_other_users_card(client, db_session, other_user):
    catalog_card = make_catalog_card(db_session)
    other_card = make_owned_card(db_session, other_user.id, catalog_card.id, quantity=1)

    resp = client.get(f"/api/cards/{other_card.id}")
    assert resp.status_code == 404


def test_bulk_add_merges_duplicate_catalog_ids(client, db_session):
    catalog_card = make_catalog_card(db_session)
    resp = client.post(
        "/api/cards/bulk",
        json={
            "items": [
                {"catalog_id": catalog_card.id, "quantity": 2},
                {"catalog_id": catalog_card.id, "quantity": 3},
            ]
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert len(body) == 1
    assert body[0]["quantity"] == 5


def test_bulk_add_with_deck_adds_to_both(client, db_session):
    catalog_card = make_catalog_card(db_session)
    deck = make_deck(db_session)

    resp = client.post(
        "/api/cards/bulk",
        json={
            "items": [{"catalog_id": catalog_card.id, "quantity": 4}],
            "deck_id": deck.id,
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body[0]["quantity"] == 4
    assert body[0]["allocated"] == 4
    assert body[0]["available"] == 0
    assert body[0]["decks"] == [
        {"deck_id": deck.id, "deck_name": deck.name, "quantity_in_deck": 4}
    ]


def test_bulk_add_rejects_phantom_deck(client, db_session):
    catalog_card = make_catalog_card(db_session)
    deck = make_deck(db_session, deck_type="phantom")

    resp = client.post(
        "/api/cards/bulk",
        json={
            "items": [{"catalog_id": catalog_card.id, "quantity": 1}],
            "deck_id": deck.id,
        },
    )
    assert resp.status_code == 400


def test_bulk_add_max_copies_per_card_enforced(client, db_session):
    catalog_card = make_catalog_card(db_session)
    deck = make_deck(db_session)

    resp = client.post(
        "/api/cards/bulk",
        json={
            "items": [{"catalog_id": catalog_card.id, "quantity": 5}],
            "deck_id": deck.id,
        },
    )
    assert resp.status_code == 400
    assert "copies" in resp.json()["detail"]

    # Nothing should have been written -- the collection add is rolled back
    # along with the deck-limit violation.
    assert client.get("/api/cards").json() == []


def test_update_card_cannot_reduce_below_allocated(client, db_session):
    catalog_card = make_catalog_card(db_session)
    resp = client.post(
        "/api/cards", json={"catalog_id": catalog_card.id, "quantity": 5}
    )
    card_id = resp.json()["id"]

    deck = make_deck(db_session)
    db_session.add(
        models.DeckCard(deck_id=deck.id, card_id=card_id, quantity_in_deck=3)
    )
    db_session.commit()

    resp = client.put(f"/api/cards/{card_id}", json={"quantity": 2})
    assert resp.status_code == 400

    resp = client.put(f"/api/cards/{card_id}", json={"quantity": 4})
    assert resp.status_code == 200
    assert resp.json()["quantity"] == 4


def test_delete_card_blocked_when_in_deck(client, db_session):
    catalog_card = make_catalog_card(db_session)
    resp = client.post(
        "/api/cards", json={"catalog_id": catalog_card.id, "quantity": 2}
    )
    card_id = resp.json()["id"]

    deck = make_deck(db_session)
    db_session.add(
        models.DeckCard(deck_id=deck.id, card_id=card_id, quantity_in_deck=1)
    )
    db_session.commit()

    resp = client.delete(f"/api/cards/{card_id}")
    assert resp.status_code == 400

    db_session.query(models.DeckCard).filter(
        models.DeckCard.card_id == card_id
    ).delete()
    db_session.commit()

    resp = client.delete(f"/api/cards/{card_id}")
    assert resp.status_code == 204
    assert db_session.get(models.Card, card_id) is None


def test_delete_all_cards_wipes_only_current_user(client, db_session, other_user):
    catalog_card = make_catalog_card(db_session)
    client.post("/api/cards", json={"catalog_id": catalog_card.id, "quantity": 1})
    make_owned_card(db_session, other_user.id, catalog_card.id, quantity=1)

    resp = client.delete("/api/cards")
    assert resp.status_code == 200
    assert resp.json()["deleted_cards"] == 1

    assert client.get("/api/cards").json() == []
    remaining = (
        db_session.query(models.Card).filter(models.Card.user_id == other_user.id).all()
    )
    assert len(remaining) == 1


def test_export_then_import_round_trip(client, db_session):
    catalog_card = make_catalog_card(db_session)
    client.post(
        "/api/cards",
        json={"catalog_id": catalog_card.id, "quantity": 3},
    )

    export_resp = client.get("/api/cards/export")
    assert export_resp.status_code == 200
    export_data = export_resp.json()
    assert len(export_data["cards"]) == 1

    client.delete("/api/cards")
    assert client.get("/api/cards").json() == []

    import_resp = client.post(
        "/api/cards/import",
        files={
            "file": (
                "collection.json",
                json.dumps(export_data),
                "application/json",
            )
        },
    )
    assert import_resp.status_code == 200
    assert import_resp.json() == {"imported": 1, "imported_quantity": 3}

    cards = client.get("/api/cards").json()
    assert len(cards) == 1
    assert cards[0]["quantity"] == 3


def test_import_rejects_non_json_file(client):
    resp = client.post(
        "/api/cards/import",
        files={"file": ("collection.txt", b"not json", "text/plain")},
    )
    assert resp.status_code == 400


def test_add_card_all_variants_expands_to_every_variant(client, db_session):
    catalog_card = make_catalog_card(db_session)
    db_session.add(
        models.CardCatalogVariant(
            card_catalog_id=catalog_card.id, variant_type="reverse_pokeball"
        )
    )
    db_session.commit()

    resp = client.post(
        "/api/cards",
        json={"catalog_id": catalog_card.id, "quantity": 2, "all_variants": True},
    )
    assert resp.status_code == 201
    variants = {v["variant_type"]: v["quantity"] for v in resp.json()["variants"]}
    assert variants == {"standard": 2, "reverse": 2, "reverse_pokeball": 2}
    assert resp.json()["quantity"] == 6


def test_update_card_variant_to_zero_deletes_just_that_variant(client, db_session):
    catalog_card = make_catalog_card(db_session)
    resp = client.post(
        "/api/cards",
        json={"catalog_id": catalog_card.id, "quantity": 1, "all_variants": True},
    )
    card_id = resp.json()["id"]

    resp = client.put(
        f"/api/cards/{card_id}",
        json={"variant_type": "reverse", "quantity": 0},
    )
    assert resp.status_code == 200
    variants = {v["variant_type"] for v in resp.json()["variants"]}
    assert variants == {"standard"}


def test_update_card_last_variant_to_zero_deletes_whole_card(client, db_session):
    catalog_card = make_catalog_card(db_session)
    resp = client.post(
        "/api/cards",
        json={"catalog_id": catalog_card.id, "variant_type": "standard", "quantity": 1},
    )
    card_id = resp.json()["id"]

    resp = client.put(
        f"/api/cards/{card_id}",
        json={"variant_type": "standard", "quantity": 0},
    )
    assert resp.status_code == 200
    assert resp.json() is None
    assert db_session.get(models.Card, card_id) is None


def test_export_import_round_trip_multiple_variants(client, db_session):
    catalog_card = make_catalog_card(db_session)
    client.post(
        "/api/cards",
        json={"catalog_id": catalog_card.id, "quantity": 2, "all_variants": True},
    )

    export_data = client.get("/api/cards/export").json()
    assert len(export_data["cards"][0]["variants"]) == 2

    client.delete("/api/cards")
    import_resp = client.post(
        "/api/cards/import",
        files={
            "file": ("collection.json", json.dumps(export_data), "application/json")
        },
    )
    assert import_resp.status_code == 200

    cards = client.get("/api/cards").json()
    assert len(cards) == 1
    variants = {v["variant_type"]: v["quantity"] for v in cards[0]["variants"]}
    assert variants == {"standard": 2, "reverse": 2}
