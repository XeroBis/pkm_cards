from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import relationship
from sqlalchemy.sql.sqltypes import TIMESTAMP

from core.database import Base
from domains.shared.variant_order import variant_order_expr


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=False)
    email = Column(Text, nullable=False, unique=True)
    pseudo = Column(Text, nullable=True)
    language = Column(Text, nullable=True)
    is_admin = Column(Boolean, nullable=False, server_default="false")
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())


class CardCatalog(Base):
    __tablename__ = "card_catalog"
    __table_args__ = (
        # GIN trigram index on the same punctuation-stripped name expression
        # `_stripped_name_column()` (backend/routers/catalog.py) filters on,
        # so a leading-wildcard ILIKE search can use an index instead of a
        # full table scan -- see documentation/decisions.md's "Card Catalog
        # Search Indexing" entry.
        Index(
            "ix_card_catalog_stripped_name_trgm",
            text(
                "replace(replace(replace(replace(name, '’', ''), '''', ''), '.', ''), ':', '') gin_trgm_ops"
            ),
            postgresql_using="gin",
        ),
    )

    id = Column(Integer, primary_key=True)
    name = Column(Text, nullable=False, index=True)
    # French display name (or `name` itself, if untranslated), kept in sync
    # by translations.reload() -- see its docstring -- so French sort
    # ordering can be a plain indexed SQL ORDER BY instead of fetching every
    # row into Python (see routers/catalog.py::browse_catalog).
    display_name = Column(Text, nullable=False, index=True)
    # Which DATA/ series folder this set was imported from, e.g. "Mega
    # Evolution", "Scarlet & Violet", "World Championships" -- literally the
    # top-level DATA/<series>/ folder name, not a derived/guessed era bucket
    # (see catalog_refresh/html_import.py and documentation/decisions.md's
    # "DATA/-driven catalog import").
    series = Column(Text)
    set_name = Column(Text, nullable=False)
    # French set title, parsed straight from the DATA/ French header HTML --
    # e.g. "Évolutions Prismatiques" vs set_name's "Prismatic Evolutions".
    set_name_fr = Column(Text, nullable=True)
    set_code = Column(Text, nullable=False, index=True)
    card_number = Column(Text, nullable=False)
    details = Column(JSON, nullable=True)
    image_path = Column(Text, nullable=False, unique=True)
    # 512-dim, L2-normalized CLIP (open_clip ViT-B-32-quickgelu) image
    # embedding of the full-res image, used by the Card Scan feature's
    # image-similarity match -- see catalog_refresh/clip_embed.py and
    # documentation/decisions.md's "Card Scan Recognition". NULL for World
    # Championship Deck (WDC) reprint sets, which are never embedded. Not
    # indexed: matching is a cosine-similarity nearest-neighbor search, which
    # a btree/GIN index can't serve, so embeddings are loaded into memory
    # instead (clip_embed.reload()).
    image_embedding = Column(ARRAY(Float))
    # Pokémon / Trainer / Energy -- not in the DATA/ HTML itself, so it's
    # read from an optional third column on {code}_rarity.txt
    # ("id,rarity,supertype") -- see catalog_refresh/html_import.py. NULL
    # for any set whose rarity.txt hasn't been updated to carry it yet.
    supertype = Column(Text, index=True)
    # The pokecardex scan-CDN URL this card's English standard image was
    # downloaded from (captured verbatim from the DATA/ grid HTML). Kept
    # after the download so catalog_refresh/variant_scraper.py can parse
    # pokecardex's own set code + slot number straight out of a real working
    # URL when probing reverse/ball-pattern variants, instead of maintaining
    # a hand-verified set_code translation table.
    source_url = Column(Text)
    rarity = Column(Text, index=True)
    card_count = Column(Integer)
    release_date = Column(Date)
    # French standard scan, downloaded from the DATA/ grid HTML's French
    # version the same way `image_path` is from the English one -- not
    # probed/guessed. `image_path` itself stays the canonical English scan
    # and the stable identifier deck/collection export-import round trips
    # match on (see routers/decks.py, routers/cards.py) -- only ever NULL if
    # this card's FR grid entry had no resolvable image, in which case
    # viewers in French fall back to the English image.
    image_path_fr = Column(Text, nullable=True)
    # Same shape/purpose as image_embedding above, computed from
    # image_path_fr instead -- Card Scan's FR mode searches only this
    # column's in-memory index, EN mode only image_embedding's (see
    # documentation/decisions.md's "Card Scan Recognition" -- these are two
    # separate search indexes, not one merged list). NULL whenever
    # image_path_fr itself is NULL (no FR scan resolved) or not yet computed.
    image_embedding_fr = Column(ARRAY(Float))
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())

    card = relationship("Card", back_populates="catalog_card", uselist=False)
    variants = relationship(
        "CardCatalogVariant",
        back_populates="catalog_card",
        cascade="all, delete-orphan",
        order_by=lambda: variant_order_expr(CardCatalogVariant.variant_type),
    )


class CardCatalogVariant(Base):
    """Which print variants a catalog card actually comes in -- see
    documentation/data-model.md's `card_catalog_variants`. Every variant a
    card's DATA/ grid HTML shows (standard, reverse, and any ball-pattern
    reverse) is written directly by catalog_refresh/html_import.py, which
    also captures each variant's own scan URL(s) here -- see
    documentation/decisions.md's "Reverse Holo Variant Types". Downloading
    the actual image bytes is a separate step
    (catalog_refresh/image_scraper.py), not tied to which variant_type this
    is."""

    __tablename__ = "card_catalog_variants"
    __table_args__ = (UniqueConstraint("card_catalog_id", "variant_type"),)

    id = Column(Integer, primary_key=True)
    card_catalog_id = Column(
        Integer, ForeignKey("card_catalog.id", ondelete="CASCADE"), nullable=False
    )
    variant_type = Column(Text, nullable=False)
    source_url_en = Column(Text, nullable=True)
    source_url_fr = Column(Text, nullable=True)
    image_path_fr = Column(Text, nullable=True)
    image_path_us = Column(Text, nullable=True)

    catalog_card = relationship("CardCatalog", back_populates="variants")


class Card(Base):
    """One collection row per catalog card, per user -- see decisions.md's
    "Multi-user Data Ownership"."""

    __tablename__ = "cards"
    __table_args__ = (UniqueConstraint("user_id", "catalog_id"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    catalog_id = Column(Integer, ForeignKey("card_catalog.id"), nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())

    catalog_card = relationship("CardCatalog", back_populates="card")
    deck_cards = relationship(
        "DeckCard", back_populates="card", cascade="all, delete-orphan"
    )
    variant_quantities = relationship(
        "CardVariantQuantity",
        back_populates="card",
        cascade="all, delete-orphan",
        order_by=lambda: variant_order_expr(CardVariantQuantity.variant_type),
    )


class CardVariantQuantity(Base):
    """How many of each print variant an owned card has -- see
    documentation/data-model.md's `card_variant_quantities`. Replaces the old
    flat cards.quantity/wdc_quantity/reverse_quantity columns."""

    __tablename__ = "card_variant_quantities"
    __table_args__ = (UniqueConstraint("card_id", "variant_type"),)

    id = Column(Integer, primary_key=True)
    card_id = Column(
        Integer, ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    variant_type = Column(Text, nullable=False)
    quantity = Column(Integer, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())

    card = relationship("Card", back_populates="variant_quantities")


class Deck(Base):
    """Deck name is unique per owner, not globally -- see Card's note above."""

    __tablename__ = "decks"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(Text, nullable=False)
    description = Column(Text)
    deck_type = Column(Text, nullable=False, server_default="normal")
    has_wdc_cards = Column(Boolean, nullable=False, server_default="false")
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())

    deck_cards = relationship(
        "DeckCard", back_populates="deck", cascade="all, delete-orphan"
    )
    deck_history = relationship(
        "DeckHistory", back_populates="deck", cascade="all, delete-orphan"
    )
    upgrade_drafts = relationship(
        "DeckUpgradeDraft", back_populates="deck", cascade="all, delete-orphan"
    )
    owner = relationship("User", foreign_keys=[user_id])


class CollectionHistory(Base):
    __tablename__ = "collection_history"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    catalog_id = Column(Integer, ForeignKey("card_catalog.id"), nullable=False)
    variant_type = Column(Text, nullable=False, server_default="standard")
    action = Column(Text, nullable=False)
    source = Column(Text, nullable=False)
    old_quantity = Column(Integer)
    new_quantity = Column(Integer)
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())

    catalog_card = relationship("CardCatalog")


class DeckHistory(Base):
    __tablename__ = "deck_history"

    id = Column(Integer, primary_key=True)
    deck_id = Column(
        Integer, ForeignKey("decks.id", ondelete="CASCADE"), nullable=False
    )
    action = Column(Text, nullable=False)
    detail = Column(Text)
    old_value = Column(Text)
    new_value = Column(Text)
    variant_type = Column(Text, nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())

    deck = relationship("Deck", back_populates="deck_history")


class Combat(Base):
    __tablename__ = "combats"

    id = Column(Integer, primary_key=True)
    deck_a_id = Column(Integer, ForeignKey("decks.id", ondelete="SET NULL"))
    player_a_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    deck_b_id = Column(Integer, ForeignKey("decks.id", ondelete="SET NULL"))
    player_b_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    winner = Column(Text, nullable=False)
    loser_score = Column(Integer, nullable=False)
    played_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())
    deck_a_snapshot = Column(JSON, nullable=False)
    deck_b_snapshot = Column(JSON, nullable=False)
    deck_a_name_snapshot = Column(Text, nullable=False)
    deck_b_name_snapshot = Column(Text, nullable=False)

    deck_a = relationship("Deck", foreign_keys=[deck_a_id])
    deck_b = relationship("Deck", foreign_keys=[deck_b_id])
    player_a = relationship("User", foreign_keys=[player_a_id])
    player_b = relationship("User", foreign_keys=[player_b_id])


class Purchase(Base):
    """A personal purchase log entry ("What I Paid") -- not linked to
    specific card_catalog/cards rows, since a purchase (e.g. a booster box)
    doesn't map to individual cards obtained. Private per user, same as
    Card/Deck."""

    __tablename__ = "purchases"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    product_name = Column(Text, nullable=False)
    price = Column(Numeric(10, 2), nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    purchased_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    source = Column(Text, nullable=True)
    description = Column(Text, nullable=True)
    sets = Column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())


class SetShare(Base):
    """A public, time-limited read-only link to one set's collection view --
    see documentation/features.md's "Share a set" and data-model.md's
    `set_shares`. Not FK'd to card_catalog (set_code is stored the same
    informational way Purchase.sets is) -- the public read recomputes owned
    quantities live against the owner's current `cards` rows, it never
    snapshots them."""

    __tablename__ = "set_shares"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    set_code = Column(Text, nullable=False)
    token = Column(Text, nullable=False, unique=True, index=True)
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    revoked_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())

    owner = relationship("User", foreign_keys=[user_id])


class DeckCard(Base):
    """`card_id` (-> cards.id) is used by `normal` deck rows; `catalog_id`
    (-> card_catalog.id) is used by `phantom` deck rows instead, letting a
    phantom deck reference the catalog directly without an owned `cards` row.
    Exactly one of the two is set per row (see the CheckConstraint below) --
    see data-model.md's "`phantom` decks"."""

    __tablename__ = "deck_cards"
    __table_args__ = (
        # Variant-inclusive: a deck can hold several rows for the same card,
        # one per print variant (standard/reverse/reverse Poké Ball/...) --
        # see documentation/data-model.md's "Variant-aware deck allocation".
        Index(
            "ix_deck_cards_deck_id_card_id_variant",
            "deck_id",
            "card_id",
            "variant_type",
            unique=True,
            postgresql_where=Column("card_id").isnot(None),
        ),
        Index(
            "ix_deck_cards_deck_id_catalog_id_variant",
            "deck_id",
            "catalog_id",
            "variant_type",
            unique=True,
            postgresql_where=Column("catalog_id").isnot(None),
        ),
        # Lets the Collection page's per-card allocated/decks lookups
        # (collection/router.py::_allocated_variant_map / _decks_map) filter by card_id
        # via an index instead of a sequential scan -- the existing indexes
        # above are both composite on deck_id first, so a card_id-only
        # WHERE can't use them.
        Index("ix_deck_cards_card_id", "card_id"),
        CheckConstraint(
            "(card_id IS NOT NULL) != (catalog_id IS NOT NULL)",
            name="ck_deck_cards_card_xor_catalog",
        ),
        # At most one deck_cards row per (deck_id, poster_slot) -- enforces
        # "at most 3 poster cards, each in its own slot" at the DB level.
        # NULL poster_slot (every non-poster row) is excluded from the
        # unique check by the partial index, same pattern as the two
        # variant-uniqueness indexes above.
        Index(
            "ix_deck_cards_deck_id_poster_slot",
            "deck_id",
            "poster_slot",
            unique=True,
            postgresql_where=Column("poster_slot").isnot(None),
        ),
    )

    id = Column(Integer, primary_key=True)
    deck_id = Column(Integer, ForeignKey("decks.id"), nullable=False)
    card_id = Column(Integer, ForeignKey("cards.id"), nullable=True)
    catalog_id = Column(Integer, ForeignKey("card_catalog.id"), nullable=True)
    variant_type = Column(Text, nullable=False, server_default="standard")
    quantity_in_deck = Column(Integer, nullable=False, default=1)
    # 0/1/2 when this card is one of the deck's up to-3 user-picked "poster"
    # cards shown in place of the deck header/list row's old auto-computed
    # hand-fan art; NULL otherwise. See documentation/features.md's "Poster
    # cards".
    poster_slot = Column(SmallInteger, nullable=True)

    deck = relationship("Deck", back_populates="deck_cards")
    card = relationship("Card", back_populates="deck_cards")
    catalog_card = relationship("CardCatalog")


class DeckUpgradeDraft(Base):
    """A named, persisted "what if" diff against a `normal` deck's current
    cards -- see data-model.md's `deck_upgrade_drafts`. Restricted to
    `normal` decks at the API level (routers/deck_upgrade_drafts.py), not by
    a DB constraint, same pattern as other cross-column rules in this
    schema."""

    __tablename__ = "deck_upgrade_drafts"
    __table_args__ = (UniqueConstraint("deck_id", "name"),)

    id = Column(Integer, primary_key=True)
    deck_id = Column(
        Integer, ForeignKey("decks.id", ondelete="CASCADE"), nullable=False
    )
    name = Column(Text, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = Column(
        TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    deck = relationship("Deck", back_populates="upgrade_drafts")
    entries = relationship(
        "DeckUpgradeDraftCard", back_populates="draft", cascade="all, delete-orphan"
    )


class DeckUpgradeDraftCard(Base):
    """One proposed add/remove line within a draft, keyed by catalog card and
    expressed as a single signed delta against the deck's current
    quantity_in_deck for that card (positive = propose adding more copies,
    negative = propose removing some) -- see data-model.md's
    `deck_upgrade_draft_cards`."""

    __tablename__ = "deck_upgrade_draft_cards"
    __table_args__ = (UniqueConstraint("draft_id", "catalog_id", "variant_type"),)

    id = Column(Integer, primary_key=True)
    draft_id = Column(
        Integer,
        ForeignKey("deck_upgrade_drafts.id", ondelete="CASCADE"),
        nullable=False,
    )
    catalog_id = Column(Integer, ForeignKey("card_catalog.id"), nullable=False)
    variant_type = Column(Text, nullable=False, server_default="standard")
    quantity_delta = Column(Integer, nullable=False)

    draft = relationship("DeckUpgradeDraft", back_populates="entries")
    catalog_card = relationship("CardCatalog")


class ShoppingList(Base):
    """A named, persisted shopping-round checklist -- see
    documentation/data-model.md's `shopping_lists`. Deliberately not linked
    to the real collection; see `ShoppingListCard.quantity_owned` below."""

    __tablename__ = "shopping_lists"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(Text, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = Column(
        TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    cards = relationship(
        "ShoppingListCard",
        back_populates="shopping_list",
        cascade="all, delete-orphan",
        order_by="ShoppingListCard.id",
    )


class ShoppingListCard(Base):
    """One parsed decklist line within a shopping list -- see
    documentation/data-model.md's `shopping_list_cards`. `quantity_owned` is
    a manual per-round tally ("secured so far"), not a reflection of the
    real collection -- see decisions.md's "Shopping Lists"."""

    __tablename__ = "shopping_list_cards"
    __table_args__ = (UniqueConstraint("shopping_list_id", "catalog_id"),)

    id = Column(Integer, primary_key=True)
    shopping_list_id = Column(
        Integer, ForeignKey("shopping_lists.id", ondelete="CASCADE"), nullable=False
    )
    catalog_id = Column(Integer, ForeignKey("card_catalog.id"), nullable=False)
    quantity_needed = Column(Integer, nullable=False)
    quantity_owned = Column(Integer, nullable=False, server_default="0")
    created_at = Column(TIMESTAMP(timezone=True), server_default=func.now())

    shopping_list = relationship("ShoppingList", back_populates="cards")
    catalog_card = relationship("CardCatalog")
