import pytest

from domains.decks import conversion
from domains.shared import models
from tests.conftest import make_catalog_card, make_deck


@pytest.fixture
def pokemon(db_session):
    return make_catalog_card(
        db_session,
        name="Mew ex",
        display_name="Mew ex",
        set_name="151",
        set_code="MEW",
        card_number="151",
        supertype="Pokémon",
        details={
            "en": {
                "abilities": [{"name": "Restart"}],
                "attacks": [{"name": "Genome Hacking"}],
            },
            "fr": {
                "abilities": [{"name": "Redémarrage"}],
                "attacks": [{"name": "Piratage du Génome"}],
            },
        },
    )


@pytest.mark.parametrize("include_sets,suffix", [(True, " (151)"), (False, "")])
def test_converter_includes_ability_then_attacks(client, pokemon, include_sets, suffix):
    response = client.post(
        "/api/convert/decklist",
        json={"text": "2 Mew ex MEW 151", "include_sets": include_sets},
    )
    assert response.status_code == 200
    assert (
        response.json()["converted_text"]
        == f"2x Mew ex [Restart | Genome Hacking]{suffix}"
    )


def test_deck_export_uses_details(client, db_session, pokemon):
    deck = make_deck(db_session, deck_type="phantom")
    db_session.add(
        models.DeckCard(deck_id=deck.id, catalog_id=pokemon.id, quantity_in_deck=2)
    )
    db_session.commit()
    response = client.get(
        f"/api/decks/{deck.id}/export/text", params={"format": "cardmarket"}
    )
    assert response.status_code == 200
    assert response.text == "2x Mew ex [Restart | Genome Hacking] (151)"


@pytest.mark.parametrize("supertype", ["Trainer", "Energy"])
def test_non_pokemon_never_render_attack_brackets(db_session, supertype):
    card = make_catalog_card(
        db_session,
        name="Technical Machine",
        supertype=supertype,
        details={"en": {"attacks": [{"name": "Evolution"}]}},
    )
    entry = conversion._entry_from_match(1, "", "", card)
    assert "[" not in conversion.render_cardmarket([entry])


def test_missing_details_and_french_exports(db_session, pokemon):
    card = make_catalog_card(db_session, name="No details", supertype="Pokémon")
    assert "[" not in conversion.render_cardmarket(
        [conversion._entry_from_match(1, "", "", card)]
    )
    names = conversion.cardmarket_move_names(pokemon, "fr")
    entry = conversion.ConvertedEntry(
        quantity=1,
        raw_line="",
        matched=True,
        name=pokemon.display_name,
        supertype="Pokémon",
        **names,
    )
    assert (
        conversion.render_cardmarket([entry]) == "1x Mew ex [Restart | Genome Hacking]"
    )


@pytest.mark.parametrize("suffix", [" (151)", ""])
def test_brackets_disambiguate_same_name_cards(db_session, pokemon, suffix):
    make_catalog_card(
        db_session,
        name="Mew ex",
        set_name="151",
        set_code="MEW",
        card_number="1",
        supertype="Pokémon",
        details={"en": {"attacks": [{"name": "Other attack"}]}},
    )
    entries = conversion.parse_cardmarket(
        db_session, f"2x Mew ex [Restart | Genome Hacking]{suffix}"
    )
    assert entries[0].catalog_id == pokemon.id


def test_incomplete_hints_keep_existing_fallback(db_session, pokemon):
    make_catalog_card(db_session, name="Mew ex", set_name="151", card_number="999")
    entries = conversion.parse_cardmarket(
        db_session, "1x Mew ex [Unknown attack] (151)"
    )
    assert entries[0].matched


def test_missing_cards_export_uses_selected_language(client, db_session, pokemon):
    pokemon.card_count = 165
    db_session.commit()
    response = client.get(
        "/api/catalog/sets/MEW/missing/text", params={"language": "fr"}
    )
    assert response.status_code == 200
    assert response.text == "1x Mew ex [Restart | Genome Hacking] (151)"


def test_single_and_combined_draft_exports(client, db_session, pokemon):
    deck = make_deck(db_session)
    draft = models.DeckUpgradeDraft(deck_id=deck.id, name="Upgrade")
    db_session.add(draft)
    db_session.flush()
    db_session.add(
        models.DeckUpgradeDraftCard(
            draft_id=draft.id, catalog_id=pokemon.id, quantity_delta=2
        )
    )
    db_session.commit()
    response = client.get(
        f"/api/decks/{deck.id}/drafts/{draft.id}/export/text",
        params={"format": "cardmarket", "mode": "full", "include_sets": "false"},
    )
    assert response.status_code == 200
    assert response.text == "2x Mew ex [Restart | Genome Hacking]"
    response = client.post(
        "/api/drafts/export/text",
        params={"format": "cardmarket", "mode": "full", "language": "fr"},
        json={"draft_ids": [draft.id]},
    )
    assert response.status_code == 200
    assert response.text == "2x Mew ex [Restart | Genome Hacking] (151)"


@pytest.mark.parametrize("gender,token", [("♀", "[F]"), ("♂", "[M]")])
def test_cardmarket_gender_names_round_trip(db_session, gender, token):
    card = make_catalog_card(
        db_session,
        name=f"Nidoran {gender}",
        supertype="Pokémon",
        details={"en": {"attacks": [{"name": "Growl"}, {"name": "Headbutt"}]}},
    )
    text = conversion.render_cardmarket([conversion._entry_from_match(1, "", "", card)])
    assert f"Nidoran {token} [Growl | Headbutt]" in text
    assert conversion.parse_cardmarket(db_session, text)[0].catalog_id == card.id


def test_30c_mew_uses_cardmarket_product_qualifier(db_session):
    card = make_catalog_card(
        db_session,
        name="Mew",
        supertype="Pokémon",
        set_code="30C",
        card_number="065",
        set_name="30th Celebration",
        details={"en": {"attacks": [{"name": "Psychic"}]}},
    )
    entry = conversion._entry_from_match(1, "", "", card)
    assert (
        conversion.render_cardmarket([entry])
        == "1x Mew [Psychic | 30C] (30th Celebration)"
    )
    entry.set_code = "MEW"
    assert (
        conversion.render_cardmarket([entry]) == "1x Mew [Psychic] (30th Celebration)"
    )


def test_set_code_selects_the_print_before_move_matching(db_session, pokemon):
    other = make_catalog_card(
        db_session,
        name="Mew ex",
        set_name="Other set",
        set_code="OTHER",
        card_number="1",
        supertype="Pokémon",
        details=pokemon.details,
    )
    entries = conversion.parse_cardmarket(
        db_session, "1x Mew ex [Restart | Genome Hacking] (other)"
    )
    assert entries[0].catalog_id == other.id


@pytest.mark.parametrize(
    "number,attack,qualifier",
    [
        ("10", "Flame Tail", "30"),
        ("20", "Wormhole", "30"),
        ("25", "Spark", "30"),
        ("113", "Pay Day", "30"),
        ("23", "Thunder Shock", "30"),
        ("24", "Volt Tackle", "30"),
        ("39", "Iron Tail", "30"),
        ("65", "Psychic", "30C"),
        ("78", "Splash", "30"),
        ("79", "Stiffen", "30"),
        ("121", "Elemental Blast", "30"),
    ],
)
def test_verified_30c_qualifiers_are_print_and_move_specific(number, attack, qualifier):
    assert conversion._cardmarket_identifiers("30C", number.zfill(3), [attack]) == [
        attack,
        qualifier,
    ]
    assert conversion._cardmarket_identifiers("OTHER", number, [attack]) == [attack]
    assert conversion._cardmarket_identifiers("30C", number, ["Different attack"]) == [
        "Different attack"
    ]


def test_unverified_30c_identifiers_are_not_guessed():
    assert conversion._cardmarket_identifiers("30C", "999", ["Pay Day"]) == ["Pay Day"]


def test_miraidon_identifier_round_trips_without_changing_details(db_session):
    card = make_catalog_card(
        db_session,
        name="Miraidon",
        set_code="30C",
        set_name="30th Celebration",
        card_number="062",
        supertype="Pokémon",
        details={"en": {"attacks": [{"name": "Mach Bolt"}, {"name": "Electro Drift"}]}},
    )
    make_catalog_card(
        db_session,
        name="Miraidon",
        set_code="30C",
        set_name="30th Celebration",
        card_number="1",
        details={"en": {"attacks": [{"name": "Mach Bolt"}]}},
    )
    entry = conversion._entry_from_match(1, "", "", card)
    text = conversion.render_cardmarket([entry])
    assert text == "1x Miraidon [Mach Bolt | Mach Bolt] (30th Celebration)"
    assert conversion.parse_cardmarket(db_session, text)[0].catalog_id == card.id
    assert card.details["en"]["attacks"][1]["name"] == "Electro Drift"
    assert conversion._cardmarket_identifiers(
        "OTHER", "62", ["Mach Bolt", "Electro Drift"]
    ) == ["Mach Bolt", "Electro Drift"]


def test_meowth_forms_get_separate_identifiers():
    assert conversion._cardmarket_identifiers("30C", "089", ["Pay Day"]) == ["Pay Day"]
    assert conversion._cardmarket_identifiers("30C", "113", ["Pay Day"]) == [
        "Pay Day",
        "30",
    ]
    assert conversion._cardmarket_identifiers("30C", "144", ["Pay Day"]) == ["Pay Day"]


@pytest.mark.parametrize("include_sets", [True, False])
@pytest.mark.parametrize(
    "name,supertype,attacks,product",
    [
        (
            "Mandibuzz",
            "Pokémon",
            ["Bone Sniper", "Blasting Wind"],
            "Mandibuzz [Bone Snipe | Blasting Wind]",
        ),
        ("Shadowy Darkness Energy", "Energy", [], "Shadowy D Energy"),
        ("Voltaic Lightning Energy", "Energy", [], "Voltaic L Energy"),
    ],
)
def test_pbl_product_names_export_and_round_trip(
    db_session, name, supertype, attacks, product, include_sets
):
    card = make_catalog_card(
        db_session,
        name=name,
        supertype=supertype,
        set_code="PBL",
        set_name="PBL",
        details={"en": {"attacks": [{"name": a} for a in attacks]}},
    )
    entry = conversion._entry_from_match(1, "", "", card)
    text = conversion.render_cardmarket([entry], include_sets=include_sets)
    assert text == f"1x {product}" + (" (PBL)" if include_sets else "")
    assert conversion.parse_cardmarket(db_session, text)[0].catalog_id == card.id
    assert entry.name == name
    assert entry.attacks == attacks
    assert name in conversion.render_tcgplayer([entry])
    entry.set_code = "OTHER"
    original = conversion.render_cardmarket([entry], include_sets=False)
    assert name in original
    if attacks:
        assert "[Bone Sniper | Blasting Wind]" in original


@pytest.mark.parametrize(
    "set_code,name,moves,product",
    [
        ("CRI", "Magnetic Metal Energy", [], "Magnetic [M] Energy"),
        ("CRI", "Nitro Fire Energy", [], "Nitro [R] Energy"),
        ("CRI", "Bubbly Water Energy", [], "Bubbly [W] Energy"),
        ("POR", "Telepathic Psychic Energy", [], "Telepathic [P] Energy"),
        ("POR", "Growing Grass Energy", [], "Growing [G] Energy"),
        ("PFL", "Lokix", ["Low Kick", "Jumping Shot"], "Lokix [Low Kick | Jump Shot]"),
        ("PFL", "Pawmot", ["Voltaic Fist"], "Pawmot [Voltage Fist]"),
        ("BLK", "Escavalier", ["Wild Lances"], "Escavalier [Wild Lance]"),
        (
            "PAF",
            "Grapploct",
            ["Slow-Acting Syncope", "Mach Cross"],
            "Grapploct [Slow-Acting Hold | Mach Cross]",
        ),
        (
            "PAR",
            "Golisopod",
            ["Powerful Cross", "Waterfall"],
            "Golisopod [Power Cross | Waterfall]",
        ),
        (
            "PAR",
            "Ferrothorn",
            ["Exoskeleton", "Spinning Needles"],
            "Ferrothorn [Exoskeleton | Spinning Needle]",
        ),
        (
            "PAR",
            "Tinkaton",
            ["Crushing Blow", "Alloyed Hammer"],
            "Tinkaton [Knock Off | Wild Press]",
        ),
        ("OBF", "Gumshoos", ["Headbang", "Crunch"], "Gumshoos [Headbutt | Crunch]"),
    ],
)
@pytest.mark.parametrize("include_sets", [True, False])
def test_set_specific_cardmarket_overrides(
    db_session, set_code, name, moves, product, include_sets
):
    card = make_catalog_card(
        db_session,
        name=name,
        set_code=set_code,
        set_name=set_code,
        supertype="Pokémon" if moves else "Energy",
        details={"en": {"attacks": [{"name": move} for move in moves]}},
    )
    # A competing print makes corrected brackets necessary for import matching.
    if moves:
        make_catalog_card(
            db_session,
            name=name,
            set_code=set_code,
            set_name=set_code,
            card_number="999",
            details={"en": {"attacks": [{"name": "Other move"}]}},
        )
    entry = conversion._entry_from_match(1, "", "", card)
    text = conversion.render_cardmarket([entry], include_sets=include_sets)
    assert text == f"1x {product}" + (f" ({set_code})" if include_sets else "")
    assert conversion.parse_cardmarket(db_session, text)[0].catalog_id == card.id
    assert entry.name == name
    assert entry.attacks == moves
    assert name in conversion.render_tcgplayer([entry])
    entry.set_code = "OTHER"
    assert product not in conversion.render_cardmarket([entry])
    assert conversion._cardmarket_identifiers(set_code, "1", ["Other move"]) == [
        "Other move"
    ]
