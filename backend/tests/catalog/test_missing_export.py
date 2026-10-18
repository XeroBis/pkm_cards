from domains.shared import models
from tests.conftest import make_catalog_card, make_owned_card


def test_missing_export_checks_exact_print_and_catalog_availability(client, db_session):
    db_session.add(models.User(id=1, email="dev@localhost"))
    db_session.commit()
    standard_owned = make_catalog_card(db_session, name="Standard owned")
    reverse_owned = make_catalog_card(db_session, name="Reverse owned")
    make_owned_card(db_session, 1, standard_owned.id)
    make_owned_card(db_session, 1, reverse_owned.id, variant_type="reverse")
    url = "/api/catalog/sets/base1/missing/text"
    assert client.get(url).text == ""
    reverse = client.get(url, params={"variant_type": "reverse"})
    assert reverse.status_code == 200
    assert "Standard owned" in reverse.text
    assert "Reverse owned" not in reverse.text
    standard = client.get(url, params={"variant_type": "standard"})
    assert "Reverse owned" in standard.text
    assert "Standard owned" not in standard.text
    assert client.get(url, params={"variant_type": "reverse_masterball"}).text == ""
    assert client.get(url, params={"variant_type": "unknown"}).status_code == 422
