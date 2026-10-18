import pytest

from domains.shared import models
from tests.conftest import make_catalog_card


@pytest.fixture(autouse=True)
def admin(db_session):
    db_session.add(models.User(id=1, email="dev@localhost", is_admin=True))
    db_session.commit()


def test_export_import_preserves_ids_and_french_names(client, db_session):
    card = make_catalog_card(db_session, display_name="Nom français")
    card_id = card.id
    payload = client.get("/api/catalog/export").json()
    payload["cards"][0]["pokemon_name"] = "Updated"
    import json

    response = client.post(
        "/api/catalog/import/metadata",
        files={
            "archive": ("cards_metadata.json", json.dumps(payload), "application/json")
        },
    )
    assert response.status_code == 200
    assert response.json() == {"created": 0, "updated": 1}
    db_session.expire_all()
    card = db_session.get(models.CardCatalog, card_id)
    assert card.name == "Updated"
    assert card.display_name == "Nom français"


def test_invalid_batch_does_not_write(client, db_session):
    import json

    card = make_catalog_card(db_session)
    original_name = card.name
    payload = client.get("/api/catalog/export").json()
    payload["cards"][0]["pokemon_name"] = "Changed"
    payload["cards"].append(dict(payload["cards"][0]))
    payload["total_cards"] = 2
    response = client.post(
        "/api/catalog/import/metadata",
        files={
            "archive": ("cards_metadata.json", json.dumps(payload), "application/json")
        },
    )
    assert response.status_code == 400
    db_session.expire_all()
    assert db_session.get(models.CardCatalog, card.id).name == original_name
