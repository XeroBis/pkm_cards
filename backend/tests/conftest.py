import itertools
import os
import uuid

# Must happen before `core.database`/`app` are imported anywhere, since the
# database module reads DATABASE_URL at import time to build its engine and
# app loads the scan embedding index as an import side effect.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://pokemon:pokemon@localhost:5432/pokemon_cards_test",
)
os.environ["REQUIRE_AUTH"] = "false"

import psycopg2  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from psycopg2 import errorcodes  # noqa: E402
from sqlalchemy import event, text  # noqa: E402

from core import database  # noqa: E402
from domains.shared import (
    models,  # noqa: E402,F401 -- registers every table on Base.metadata
)


def _create_test_database() -> None:
    url = database.engine.url
    conn = psycopg2.connect(
        dbname="postgres",
        user=url.username,
        password=url.password,
        host=url.host,
        port=url.port,
    )
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(f'CREATE DATABASE "{url.database}"')
    except psycopg2.errors.lookup(errorcodes.DUPLICATE_DATABASE):
        pass
    finally:
        conn.close()


_create_test_database()
_test_schema = f"pytest_{uuid.uuid4().hex}"
with database.engine.begin() as _conn:
    _conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    _conn.execute(text(f'CREATE SCHEMA "{_test_schema}"'))


@event.listens_for(database.engine, "connect")
def _use_test_schema(dbapi_connection, connection_record):
    # Set outside a transaction so a rollback cannot reset the search path.
    previous_autocommit = dbapi_connection.autocommit
    dbapi_connection.autocommit = True
    try:
        with dbapi_connection.cursor() as cursor:
            cursor.execute(f'SET search_path TO "{_test_schema}", public')
    finally:
        dbapi_connection.autocommit = previous_autocommit


# Existing pooled connections predate the search-path listener.
database.engine.dispose()
# The schema is new; do not let existence checks find stale public tables.
database.Base.metadata.create_all(bind=database.engine, checkfirst=False)

import app  # noqa: E402 -- safe to import now that the schema exists


@pytest.fixture(scope="session", autouse=True)
def _remove_test_schema():
    """Each run uses current models in its own disposable Postgres schema."""
    yield
    with database.engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA "{_test_schema}" CASCADE'))
    database.engine.dispose()


@pytest.fixture
def db_session():
    session = database.SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client():
    with TestClient(app.app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _clean_tables():
    yield
    with database.engine.begin() as conn:
        for table in reversed(database.Base.metadata.sorted_tables):
            conn.execute(table.delete())


DEV_USER_ID = 1

_seq_counter = itertools.count(1)


@pytest.fixture
def other_user(db_session):
    user = models.User(id=2, email="other@localhost")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def make_catalog_card(db_session, **overrides) -> models.CardCatalog:
    n = next(_seq_counter)
    defaults = dict(
        name=f"Test Card {n}",
        display_name=f"Test Card {n}",
        set_name="Base Set",
        set_code="base1",
        card_number=str(n),
        image_path=f"/images/test-{n}.png",
    )
    defaults.update(overrides)
    card = models.CardCatalog(**defaults)
    db_session.add(card)
    db_session.commit()
    db_session.refresh(card)
    # Every catalog card has 'standard'/'reverse' unconditionally -- see
    # documentation/decisions.md's "Reverse Holo Variant Types".
    db_session.add(
        models.CardCatalogVariant(card_catalog_id=card.id, variant_type="standard")
    )
    db_session.add(
        models.CardCatalogVariant(card_catalog_id=card.id, variant_type="reverse")
    )
    db_session.commit()
    return card


def make_owned_card(
    db_session, user_id, catalog_id, quantity=1, variant_type="standard"
) -> models.Card:
    """A `cards` row with a single 'standard' (by default) `card_variant_quantities`
    row -- the direct-ORM equivalent of POST /api/cards, for tests that need
    to seed ownership without going through the API."""
    card = models.Card(user_id=user_id, catalog_id=catalog_id)
    db_session.add(card)
    db_session.flush()
    db_session.add(
        models.CardVariantQuantity(
            card_id=card.id,
            variant_type=variant_type,
            quantity=quantity,
        )
    )
    db_session.commit()
    db_session.refresh(card)
    return card


def make_deck(db_session, user_id=DEV_USER_ID, **overrides) -> models.Deck:
    # get_current_user only provisions the dev user's `users` row as a side
    # effect of a request (see auth.py::_provision_user) -- decks fixed up
    # directly through the ORM need it to exist upfront for the FK.
    if db_session.get(models.User, user_id) is None:
        db_session.add(models.User(id=user_id, email="dev@localhost"))
        db_session.commit()

    defaults = dict(name=f"Deck {next(_seq_counter)}", deck_type="normal")
    defaults.update(overrides)
    deck = models.Deck(user_id=user_id, **defaults)
    db_session.add(deck)
    db_session.commit()
    db_session.refresh(deck)
    return deck
