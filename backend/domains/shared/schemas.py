from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_serializer

# ---- users ----


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    pseudo: str | None = None
    language: str | None = None
    is_admin: bool = False
    created_at: datetime


# ---- card_catalog ----


# ---- print variants ----


class CardCatalogVariantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    variant_type: str
    image_path_fr: str | None = None
    image_path_us: str | None = None


class CardVariantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    variant_type: str
    quantity: int
    # Populated by _to_cards_out from the sibling card_catalog_variants row
    # (not on CardVariantQuantity itself) so the Collection page can render
    # each owned variant's own scan instead of always the standard print --
    # see documentation/features.md's "Search & filter the collection".
    image_path_fr: str | None = None
    image_path_us: str | None = None


# ---- card_catalog (continued) ----


class CardCatalogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    details: dict | None = None
    name: str
    set_name: str
    set_name_fr: str | None = None
    set_code: str
    card_number: str
    image_path: str
    source_url: str | None = None
    supertype: str | None = None
    rarity: str | None = None
    series: str | None = None
    card_count: int | None = None
    release_date: date | None = None
    created_at: datetime
    variants: list[CardCatalogVariantOut] = []


class CardCatalogPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[CardCatalogOut]


class MissingCardIntervalOut(BaseModel):
    """An inclusive run of missing numeric card numbers within one set."""

    start_number: int
    end_number: int


class MissingSetIntervalsOut(BaseModel):
    """The compact, shop-friendly missing-number view for a single set."""

    set_code: str
    set_name: str
    series: str | None = None
    symbol_path: str | None = None
    missing_count: int
    intervals: list[MissingCardIntervalOut]
    missing_numbers: list[int]
    owned_numbers: list[int]
    excluded_numbers: list[int]


class CardCatalogNameUpdate(BaseModel):
    name: str = Field(min_length=1)


# ---- cards (collection) ----


class CardCreate(BaseModel):
    catalog_id: int
    variant_type: str = "standard"
    quantity: int = Field(default=1, ge=1)
    all_variants: bool = False


class CardVariantUpdate(BaseModel):
    variant_type: str = "standard"
    quantity: int = Field(
        ge=0,
        description="0 deletes this variant's row (see data-model.md's "
        "card_variant_quantities) -- if it's the last remaining variant, "
        "the whole card row is deleted too, same as DELETE /api/cards/{id}.",
    )


class CardUpdate(CardVariantUpdate):
    pass


class CardBulkAddItem(BaseModel):
    catalog_id: int
    variant_type: str = "standard"
    quantity: int = Field(ge=1)
    all_variants: bool = False


class CardBulkAddRequest(BaseModel):
    items: list[CardBulkAddItem]
    deck_id: int | None = None


class CardDeckUsage(BaseModel):
    deck_id: int
    deck_name: str
    quantity_in_deck: int


class CardCatalogDeckUsage(BaseModel):
    """Which of a catalog card's decks to show in the shared card detail
    modal, regardless of which page opened it (Browse/Collection/Set
    detail) -- see GET /api/catalog/{catalog_id}/deck-usage. `allocated_decks`
    are real normal decks holding owned copies (empty if the card isn't
    owned, or owned but not allocated to any deck); `phantom_decks` are
    phantom want-lists referencing this catalog card, shown regardless of
    ownership since a phantom row doesn't require owning the card."""

    allocated_decks: list[CardDeckUsage] = []
    phantom_decks: list[CardDeckUsage] = []


class CardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    catalog_id: int
    variants: list[CardVariantOut] = []
    quantity: int
    created_at: datetime
    name: str
    set_name: str
    set_code: str
    card_number: str
    image_path: str
    supertype: str | None = None
    rarity: str | None = None
    series: str | None = None
    card_count: int | None = None
    release_date: date | None = None
    allocated: int
    allocated_variants: dict[str, int]
    available: int
    decks: list[CardDeckUsage] = []


class CardPage(BaseModel):
    """Paginated `GET /api/cards` response -- see data-model.md's
    "Computed Values" for why `total_quantity` (sum across every matching
    card, not just this page) and `collection_total_quantity` (sum across
    the whole collection, ignoring filters) ride along instead of being
    separate requests."""

    total: int
    page: int
    page_size: int
    total_quantity: int
    collection_total_quantity: int
    items: list[CardOut]


class SetOption(BaseModel):
    set_code: str
    set_name: str


class CardFilterOptions(BaseModel):
    """Distinct values to populate the Collection page's filter dropdowns,
    computed over the user's whole collection regardless of any filter
    currently applied -- see features.md's "Search & filter the
    collection"."""

    sets: list[SetOption]
    rarities: list[str]
    owned_variant_types: list[str]


# ---- collection history ----


class CollectionHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    catalog_id: int
    variant_type: str
    action: str
    source: str
    old_quantity: int | None = None
    new_quantity: int | None = None
    created_at: datetime
    name: str
    set_name: str
    image_path: str


class CollectionHistoryPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[CollectionHistoryOut]


# ---- decks ----


class DeckCreate(BaseModel):
    name: str
    description: str | None = None
    deck_type: Literal["normal", "phantom"] = "normal"
    decklist_text: str | None = None


class DeckUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    # Up to 3 deck_cards.id values (must belong to this deck), in display
    # order -- becomes the deck's poster_slot 0/1/2. Omitted leaves the
    # current poster selection untouched; `[]` clears it. See
    # documentation/features.md's "Poster cards".
    poster_card_ids: list[int] | None = None


class DeckOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    deck_type: str
    has_wdc_cards: bool
    created_at: datetime
    total_cards: int
    poster_cards: list[DeckCardOut] = []


# ---- deck_cards ----


class DeckCardCreate(BaseModel):
    card_id: int | None = None
    catalog_id: int | None = None
    variant_type: str = "standard"
    quantity_in_deck: int = Field(ge=1)


class DeckCardUpdate(BaseModel):
    quantity_in_deck: int = Field(ge=1)


class DeckBulkAddItem(BaseModel):
    card_id: int
    variant_type: str = "standard"
    all_variants: bool = False
    quantity_in_deck: int = Field(ge=1)


class DeckBulkAddRequest(BaseModel):
    items: list[DeckBulkAddItem]


class DeckCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    card_id: int | None = None
    catalog_id: int | None = None
    variant_type: str = "standard"
    quantity_in_deck: int
    name: str
    set_name: str
    image_path: str
    available: int | None = None
    owned: int | None = None
    allocated_decks: list[CardDeckUsage] = []
    supertype: str | None = None


class DeckPasteAddRequest(BaseModel):
    decklist_text: str


class DeckDetailOut(DeckOut):
    cards: list[DeckCardOut]


class DeckCopyRequest(BaseModel):
    name: str


class DeckCombatOption(BaseModel):
    """A read-only, cross-user deck reference for the Combat Log's deck
    pickers -- name/type/owner only, never card contents. See
    decisions.md's "Multi-user Data Ownership"."""

    id: int
    name: str
    deck_type: str
    has_wdc_cards: bool
    owner_id: int
    owner_label: str


# ---- deck history ----


class DeckHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    deck_id: int
    action: str
    detail: str | None = None
    old_value: str | None = None
    new_value: str | None = None
    variant_type: str | None = None
    created_at: datetime


class DeckHistoryPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[DeckHistoryOut]


# ---- deck upgrade drafts ----


class DeckUpgradeDraftCreate(BaseModel):
    name: str
    decklist_text: str | None = None


class DeckUpgradeDraftUpdate(BaseModel):
    name: str


class DeckUpgradeDraftPasteRequest(BaseModel):
    decklist_text: str


class DeckUpgradeDraftEntryUpdate(BaseModel):
    quantity_delta: int


class DeckUpgradeDraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    deck_id: int
    name: str
    created_at: datetime
    updated_at: datetime
    entry_count: int


class DeckUpgradeDraftEntryOut(BaseModel):
    catalog_id: int
    variant_type: str = "standard"
    name: str
    set_name: str
    image_path: str
    supertype: str | None = None
    baseline_quantity: int
    quantity_delta: int
    result_quantity: int
    owned: int
    available: int


class DeckUpgradeDraftResultCard(BaseModel):
    catalog_id: int
    variant_type: str = "standard"
    name: str
    set_name: str
    image_path: str
    supertype: str | None = None
    quantity_in_deck: int


class DeckUpgradeDraftDetailOut(BaseModel):
    id: int
    deck_id: int
    name: str
    created_at: datetime
    updated_at: datetime
    current_cards: list[DeckCardOut]
    entries: list[DeckUpgradeDraftEntryOut]
    result_cards: list[DeckUpgradeDraftResultCard]
    result_total: int
    can_apply: bool


class DraftPickerItemOut(BaseModel):
    """One row in the cross-deck "combine drafts" picker -- see
    documentation/features.md's "Combined draft export"."""

    id: int
    deck_id: int
    deck_name: str
    name: str
    updated_at: datetime
    result_total: int


class MultiDraftExportRequest(BaseModel):
    draft_ids: list[int] = Field(min_length=1)


class MultiSetExportRequest(BaseModel):
    """Body for the Sets page's "combine sets export" -- see
    documentation/features.md's "Combined sets missing-cards export"."""

    set_codes: list[str] = Field(min_length=1)


# ---- export / import ----


class CollectionExportItem(BaseModel):
    name: str
    set_name: str
    set_code: str
    card_number: str
    image_path: str
    variants: list[CardVariantOut] = []


class CollectionExport(BaseModel):
    cards: list[CollectionExportItem]


class CollectionWipeResult(BaseModel):
    deleted_cards: int
    deleted_decks: int


class CollectionImportResult(BaseModel):
    imported: int
    imported_quantity: int


class DeckExportCardItem(BaseModel):
    name: str
    set_code: str
    card_number: str
    variant_type: str = "standard"
    quantity_in_deck: int


class DeckExportDraftEntry(BaseModel):
    name: str
    set_code: str
    card_number: str
    variant_type: str = "standard"
    quantity_delta: int


class DeckExportDraft(BaseModel):
    name: str
    entries: list[DeckExportDraftEntry]


class DeckExport(BaseModel):
    name: str
    description: str | None = None
    deck_type: str = "normal"
    cards: list[DeckExportCardItem]
    drafts: list[DeckExportDraft] | None = None

    @model_serializer(mode="wrap")
    def _serialize(self, handler):
        data = handler(self)
        if not data.get("drafts"):
            data.pop("drafts", None)
        return data


class DeckExportAll(BaseModel):
    decks: list[DeckExport]


class DeckWipeResult(BaseModel):
    deleted_decks: int


class CardCatalogExportItem(BaseModel):
    details: dict | None = None
    pokemon_name: str
    display_name: str | None = None
    set_name: str
    set_name_fr: str | None = None
    set_code: str
    card_number: str
    local_path: str
    card_page_url: str | None = None
    supertype: str | None = None
    rarity: str | None = None
    series: str | None = None
    card_count: int | None = None
    release_date: date | None = None
    # Unlike CollectionExportItem,
    # this DTO is a full card_catalog snapshot for backup/restore (not a
    # match-by-image_path payload), so it deliberately does carry the
    # language-resolved French fields.
    image_path_fr: str | None = None
    variants: list[CardCatalogVariantOut] = []


class CardCatalogExport(BaseModel):
    total_cards: int
    cards: list[CardCatalogExportItem]


# ---- combats ----


class CombatSnapshotCard(BaseModel):
    card_id: int
    variant_type: str = "standard"
    quantity_in_deck: int
    name: str
    set_name: str
    image_path: str
    supertype: str | None = None


class CombatCreate(BaseModel):
    deck_a_id: int
    player_a_id: int
    deck_b_id: int
    player_b_id: int
    winner: Literal["a", "b"]
    loser_score: int = Field(ge=1, le=6)
    played_at: datetime | None = None


class CombatUpdate(BaseModel):
    deck_a_id: int
    player_a_id: int
    deck_b_id: int
    player_b_id: int
    winner: Literal["a", "b"]
    loser_score: int = Field(ge=1, le=6)
    played_at: datetime


class CombatOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    deck_a_id: int | None
    deck_a_name: str
    player_a_id: int
    player_a_email: str
    player_a_pseudo: str | None = None
    deck_b_id: int | None
    deck_b_name: str
    player_b_id: int
    player_b_email: str
    player_b_pseudo: str | None = None
    winner: Literal["a", "b"]
    loser_score: int
    played_at: datetime
    created_at: datetime
    deck_a_snapshot: list[CombatSnapshotCard]
    deck_b_snapshot: list[CombatSnapshotCard]


class CombatExportItem(BaseModel):
    deck_a_name: str
    deck_a_owner_email: str | None = None
    player_a_email: str
    player_a_pseudo: str | None = None
    deck_b_name: str
    deck_b_owner_email: str | None = None
    player_b_email: str
    player_b_pseudo: str | None = None
    winner: Literal["a", "b"]
    loser_score: int
    played_at: datetime
    deck_a_snapshot: list[CombatSnapshotCard]
    deck_b_snapshot: list[CombatSnapshotCard]


class CombatExportAll(BaseModel):
    combats: list[CombatExportItem]


class CombatWipeResult(BaseModel):
    deleted_combats: int


# ---- purchases ("What I Paid") ----


class PurchaseCreate(BaseModel):
    product_name: str
    price: Decimal = Field(ge=0)
    quantity: int = Field(default=1, ge=1)
    purchased_at: datetime | None = None
    source: str | None = None
    description: str | None = None
    sets: list[str] = Field(default_factory=list)


class PurchaseUpdate(BaseModel):
    product_name: str
    price: Decimal = Field(ge=0)
    quantity: int = Field(ge=1)
    purchased_at: datetime
    source: str | None = None
    description: str | None = None
    sets: list[str] = Field(default_factory=list)


class PurchaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_name: str
    price: Decimal
    quantity: int
    purchased_at: datetime
    source: str | None
    description: str | None
    sets: list[str]
    created_at: datetime


class PurchaseExportItem(BaseModel):
    product_name: str
    price: Decimal
    quantity: int
    purchased_at: datetime
    source: str | None = None
    description: str | None = None
    sets: list[str] = Field(default_factory=list)


class PurchaseExportAll(BaseModel):
    purchases: list[PurchaseExportItem]


class PurchaseWipeResult(BaseModel):
    deleted_purchases: int


# ---- decklist converter ----


class DecklistConvertRequest(BaseModel):
    text: str
    include_sets: bool = True


class DecklistConvertEntry(BaseModel):
    quantity: int
    matched: bool
    name: str
    set_name: str | None = None
    set_code: str | None = None
    card_number: str | None = None
    image_path: str | None = None
    catalog_id: int | None = None


class DecklistConvertResponse(BaseModel):
    detected_format: Literal["tcgplayer", "cardmarket"] | None
    converted_text: str
    entries: list[DecklistConvertEntry]


# ---- shopping lists ----


class ShoppingListCreate(BaseModel):
    name: str
    decklist_text: str | None = None


class ShoppingListRename(BaseModel):
    name: str


class ShoppingListPasteRequest(BaseModel):
    decklist_text: str


class ShoppingListCardUpdate(BaseModel):
    quantity_owned: int = Field(ge=0)


class ShoppingListCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    catalog_id: int
    name: str
    display_name: str
    set_name: str
    image_path: str
    image_path_fr: str | None
    quantity_needed: int
    quantity_owned: int


class ShoppingListOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    created_at: datetime
    updated_at: datetime
    total_cards: int
    total_quantity_needed: int
    fully_got_cards: int


class ShoppingListDetailOut(ShoppingListOut):
    cards: list[ShoppingListCardOut]


class ShoppingListPasteResult(BaseModel):
    shopping_list: ShoppingListDetailOut
    lines_added: int
    lines_skipped: int


# ---- set_shares ----

SHARE_DURATION_DAYS: list[int] = [1, 3, 7, 30]


class ShareCreate(BaseModel):
    set_code: str
    duration_days: int


class ShareOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    set_code: str
    set_name: str | None = None
    token: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None

    @computed_field
    @property
    def status(self) -> Literal["active", "expired", "revoked"]:
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at <= datetime.now(self.expires_at.tzinfo):
            return "expired"
        return "active"


class SharedSetCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    set_code: str
    set_name: str
    card_number: str
    image_path: str
    rarity: str | None = None
    supertype: str | None = None
    quantity_owned: int
    variants: list[CardVariantOut] = []
    # Catalog print types this card actually comes in (standard/reverse/ball
    # patterns), same shape CardCatalogOut.variants uses -- needed to render
    # the "show variants" exploded tile grid on the public share page too.
    print_variants: list[CardCatalogVariantOut] = []


class SharedSetOut(BaseModel):
    set_code: str
    set_name: str
    card_count: int | None = None
    release_date: date | None = None
    expires_at: datetime
    cards: list[SharedSetCardOut]


# ---- card scan ----


class ScanCard(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    set_code: str
    set_name: str
    card_number: str
    image_path: str


class ScanVariantQuantity(BaseModel):
    variant_type: str
    quantity: int


class ScanCandidate(BaseModel):
    card: ScanCard
    owned: bool = False
    variants: list[ScanVariantQuantity] = []


class ScanResult(BaseModel):
    matched: bool
    card: ScanCard | None = None
    owned: bool = False
    variants: list[ScanVariantQuantity] = []
    # Populated only when matched is False and at least one catalog card
    # cleared clip_embed.CANDIDATE_SIMILARITY_THRESHOLD -- lets the Scan
    # page offer a manual pick instead of a flat "no match" (see
    # documentation/decisions.md's "Card Scan Recognition").
    candidates: list[ScanCandidate] = []
