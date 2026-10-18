import json

from domains.shared import models
from tests.conftest import make_catalog_card, make_deck, make_owned_card


def test_deck_import_uses_set_code_and_card_number_not_image_path(client, db_session):
    catalog_card = make_catalog_card(
        db_session,
        name="Lillie's Clefairy ex",
        set_code="ASC",
        card_number="76",
        image_path="Mega Evolution/ASC/cards/76_lillies_clefairy_ex_standard_EN.jpg",
    )

    response = client.post(
        "/api/decks/import",
        files={
            "file": (
                "deck.json",
                json.dumps(
                    {
                        "name": "Imported want list",
                        "deck_type": "phantom",
                        "cards": [
                            {
                                "name": "Lillie's Clefairy ex",
                                "set_code": "ASC",
                                "card_number": "76",
                                "image_path": "obsolete/076_lillies_clefairy_ex.jpg",
                                "set_name": "Old Ascended Heroes",
                                "quantity_in_deck": 2,
                            }
                        ],
                    }
                ),
                "application/json",
            )
        },
    )

    assert response.status_code == 201
    deck = client.get(f'/api/decks/{response.json()["id"]}').json()
    assert deck["cards"][0]["catalog_id"] == catalog_card.id


def test_bulk_deck_import_uses_set_code_and_card_number_not_image_path(
    client, db_session
):
    catalog_card = make_catalog_card(
        db_session, set_code="ASC", card_number="76", image_path="current-card.jpg"
    )

    response = client.post(
        "/api/decks/import-all",
        files={
            "file": (
                "decks.json",
                json.dumps(
                    {
                        "decks": [
                            {
                                "name": "Bulk imported want list",
                                "deck_type": "phantom",
                                "cards": [
                                    {
                                        "set_code": "ASC",
                                        "card_number": "76",
                                        "image_path": "obsolete-card.jpg",
                                        "quantity_in_deck": 1,
                                    }
                                ],
                            }
                        ]
                    }
                ),
                "application/json",
            )
        },
    )

    assert response.status_code == 201
    deck = client.get(f'/api/decks/{response.json()[0]["id"]}').json()
    assert deck["cards"][0]["catalog_id"] == catalog_card.id


def test_deck_exports_omit_set_name_and_image_path(client, db_session):
    catalog_card = make_catalog_card(
        db_session, set_code="ASC", card_number="76", image_path="current-card.jpg"
    )
    deck = make_deck(db_session, name="Export me")
    owned_card = make_owned_card(db_session, deck.user_id, catalog_card.id, quantity=1)
    db_session.add(
        models.DeckCard(deck_id=deck.id, card_id=owned_card.id, quantity_in_deck=1)
    )
    draft = models.DeckUpgradeDraft(deck_id=deck.id, name="Draft")
    db_session.add(draft)
    db_session.flush()
    db_session.add(
        models.DeckUpgradeDraftCard(
            draft_id=draft.id,
            catalog_id=catalog_card.id,
            quantity_delta=1,
        )
    )
    db_session.commit()

    response = client.get(f"/api/decks/{deck.id}/export")

    assert response.status_code == 200
    entry = response.json()["cards"][0]
    assert entry["set_code"] == "ASC"
    assert entry["card_number"] == "76"
    assert "set_name" not in entry
    assert "image_path" not in entry
    draft_entry = response.json()["drafts"][0]["entries"][0]
    assert "set_name" not in draft_entry
    assert "image_path" not in draft_entry

    bulk_response = client.get("/api/decks/export")
    assert bulk_response.status_code == 200
    bulk_entry = bulk_response.json()["decks"][0]["cards"][0]
    assert "set_name" not in bulk_entry
    assert "image_path" not in bulk_entry
