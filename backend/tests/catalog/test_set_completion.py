from domains.shared import models
from tests.conftest import make_catalog_card, make_owned_card


def test_completion_matches_exact_rarity_and_print(client, db_session):
    db_session.add(models.User(id=1, email="dev@localhost"))
    db_session.commit()
    common = make_catalog_card(
        db_session, rarity="Common", card_number="1", card_count=1
    )
    secret = make_catalog_card(
        db_session, rarity="Ultra Rare", card_number="2", card_count=1
    )
    make_owned_card(db_session, 1, common.id, variant_type="reverse")
    make_owned_card(db_session, 1, secret.id)

    def completion(**params):
        response = client.get("/api/catalog/sets", params=params)
        assert response.status_code == 200
        return next(row for row in response.json() if row["set_code"] == "base1")[
            "completion_percent"
        ]

    assert completion(variant_type=["standard", "reverse"]) == 50
    assert completion(variant_type=["standard", "reverse"], rarity="Common") == 50
    assert completion(variant_type=["standard", "reverse", "standard"]) == 50
    assert completion(variant_type="standard") == 50
    assert completion(variant_type="reverse", rarity="Common") == 100
    assert completion(variant_type="standard", rarity="Common") == 0
    assert completion(variant_type="standard", rarity="Ultra Rare") == 100
    assert completion(variant_type="standard", rarity="Uncommon") is None
    assert completion(variant_type="reverse_masterball") is None
    assert (
        client.get("/api/catalog/sets", params={"variant_type": "unknown"}).status_code
        == 422
    )


def test_no_rarity_sets_do_not_ignore_selected_rarity(client, db_session):
    db_session.add(models.User(id=1, email="dev@localhost"))
    db_session.commit()
    card = make_catalog_card(db_session, rarity="No Rarity", card_number="promo")
    make_owned_card(db_session, 1, card.id)
    response = client.get(
        "/api/catalog/sets", params={"variant_type": "standard", "rarity": "Common"}
    )
    assert response.json()[0]["completion_percent"] is None
    response = client.get(
        "/api/catalog/sets", params={"variant_type": "standard", "rarity": "No Rarity"}
    )
    assert response.json()[0]["completion_percent"] == 100
