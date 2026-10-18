# Data Model

Catalog JSON import merges by `(set_code, card_number)`, preserving primary keys and user references; ambiguous identities are rejected. Variants merge by type; absent cards/variants and existing variant source URLs remain. Changed scan paths invalidate the corresponding embedding. `display_name` is exported/restored; older exports retain existing display names or initialize new rows from `pokemon_name`.

## Entities

**No `revoked_tokens` table here, and `users` is a local shadow table, not the
auth source of truth.** Login accounts and revoked-token tracking used to
live in this app's own Postgres (ported from `workout`); both moved to the
separate `auth-service` project's own database when authentication was
centralized — see `decisions.md`'s "Authentication" entry. This app's
backend trusts `X-User-Id`/`X-User-Email`/`X-User-Pseudo`/`X-User-Language` headers set by `vps-edge` and
never queries `auth-service`'s own `users` table directly. It does keep a
local `users` table (below) — not for authentication, but because
`combats.player_a_id`/`player_b_id` (see below) need a local FK target for
"which registered user played this deck," the same reason `workout`/`site`
kept a local shadow `users` table when it made the same move (see
`decisions.md`'s "Authentication" entry).

### `users` — local shadow of auth-service accounts

One row per distinct `X-User-Id` this backend has ever seen on an
authenticated request — not populated proactively, but lazily
get-or-created on first request from that user (`backend/auth.py::get_current_user`,
mirroring `site/backend/auth.py::_provision_user`). `id` is `auth-service`'s
own numeric user id (not a locally-generated one), so it stays consistent
with the `X-User-Id` header on every future request from that account.

| Column     | Type    | Notes                                                    |
|------------|---------|-------------------------------------------------------------|
| id         | INTEGER | Primary key. Matches `auth-service`'s `users.id`, not auto-generated locally. |
| email      | TEXT    | Unique. From `X-User-Email`, refreshed on every request in case it's stale. |
| pseudo     | TEXT    | Optional display name, `NULL` until set. Read-only shadow of `auth-service`'s canonical `users.pseudo` — sourced from `X-User-Pseudo`, refreshed on every request the same way `email` is, same as `site`'s identical `users.pseudo` column. |
| language   | TEXT    | Optional `"en"`/`"fr"` preference, `NULL` until set. Read-only shadow of `auth-service`'s canonical `users.language` — sourced from `X-User-Language`, refreshed the same way as `pseudo`. Drives the app's i18n locale (`ngx-translate`), the language-resolved card `name` returned by authenticated display APIs (`display_name` in French, `name` in English), and the matching language-aware catalog sort (see `features.md`'s "Card name language"). |
| is_admin   | BOOLEAN | Default `false`. Local-only — unlike the columns above, this is **not** a shadow of anything in `auth-service`; it's Pokemon-cards-specific and has no UI to set it, only a direct `UPDATE` (see `features.md`'s "Admin users"). Gates the Catalog Management page via `backend/auth.py::require_admin`. |
| created_at | TIMESTAMPTZ | Set on first provision (DB default `now()`)          |

`GET /api/users` lists every locally-known user (i.e. everyone who has ever hit this app while logged in) — used to populate the Combat Log's player pickers (see `features.md`), displaying `pseudo` when set and falling back to `email` otherwise. Pseudo/language are set/changed at `auth.alanbignon.com`, not here — this app has no pseudo- or language-editing UI of its own. A user who has registered with `auth-service` but never opened this app won't appear until their first request.

### `card_catalog` — every known card (reference data)

The full universe of Pokémon cards, imported from hand-saved pokecardex.com HTML under the project-root `DATA/` folder (see `architecture.md`'s "Card Catalog & Images" and `decisions.md`'s "DATA/-driven catalog import") — no live scraping of any third-party site. One row per card slot in `DATA/<series>/<set_code>/`. This is reference data, not something the user edits directly, aside from the one exception below. The DB is the sole source of truth for this data; `GET /api/catalog/export` generates a JSON snapshot on demand from this table.

**One user-editable exception:** `PATCH /api/catalog/{id}` lets the Browse page's card detail edit mode correct a row's `name` — see `features.md`'s "Card detail view". Every other `card_catalog` field stays import-owned.

Card text is stored in nullable `details` JSON, keyed by `en` and `fr`, imported from TCGdex for unambiguously matched ordinary sets. Each language contains the available name, HP, types, stage, evolveFrom, attacks (name/cost/damage/effect), abilities, effect, weaknesses, resistances, retreat, illustrator, and regulationMark. Missing fields remain absent. DATA-owned names and identities remain authoritative. Catalog export/import includes details; older imports without this field preserve existing details.

| Column       | Type    | Notes                                                              |
|--------------|---------|---------------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                        |
| name         | TEXT    | English card name, straight from the DATA/ English grid HTML's `alt` text. `Basic <letter/element> Energy` forms are canonicalized to their generic element form (e.g. "Fire Energy") via `catalog_refresh/energy_names.py::canonical_energy_name()`, applied at import time. Dated prints in the dedicated `Energies` set retain their print-identifying name and optional source-number suffix (e.g. "Water Energy (2022) /104"); `is_basic_energy()` still recognizes them as unlimited Basic Energy for deck validation. |
| display_name | TEXT    | French card name, straight from the DATA/ French grid HTML's `alt` text — no separate translation table or lookup, the DATA/ source already carries both languages per card. Falls back to `name` if the French grid had no entry for this slot. Authenticated display APIs return it as their `name` field for French viewers; English viewers receive `name`. `PATCH /api/catalog/{id}` updates only the English `name`; fix the French source data instead. Indexed (btree). |
| series       | TEXT    | Literally the top-level `DATA/<series>/` folder name this set was imported from (e.g. "Mega Evolution", "Scarlet & Violet", "World Championships") — not a derived/guessed era bucket, see `architecture.md`. It remains the stable grouping and image-path key; `GET /api/catalog/sets` additionally returns a language-resolved `series_display_name` sourced from that folder's optional `name.txt`. |
| set_name     | TEXT    | English set title, from the header HTML's `<h1>` (e.g. "151", "Scarlet & Violet") |
| set_name_fr  | TEXT    | French set title, from the French header HTML's `<h1>`. `NULL`-able (fallback: display `set_name`). |
| set_code     | TEXT    | The `DATA/<series>/<set_code>/` folder name (e.g. "MEW", "SVI") |
| card_number  | TEXT    | Numbering within the set, parsed from the final numeric segment of each set's grid scan image's CDN `src` URL (e.g. `.../30C/FR/160.jpg` means `160`) — including World Championships, whose grid `src` number is its own set's slot, not the card's number in the original set it reprints. The dedicated `Energies` set is the only exception: its alt text has no ID and its CDN filenames do not reflect grid order, so its cards are numbered `1`, `2`, … by their position in the saved HTML. `alt` is otherwise used only for the card name because its displayed number can be wrong (or, for World Championships, is the card's number from its original set) — see `catalog_refresh/html_import.py`. Not globally unique (see note below). |
| image_path   | TEXT    | Relative path under `backend/data/`, e.g. `Scarlet & Violet/SVI/cards/001_sprigatito_standard_EN.jpg`. Unique. Before a scan is downloaded, it temporarily has the internal form `__pending__/<set_code>/<scan-slot>_<card_number>`. The saved filename retains that scan-slot prefix for World Championships too (e.g. `.../cards/56_56_cheryl_standard_EN.jpg`), a defensive holdover from when WDC card numbers could repeat across slots; ordinary-set filenames remain unchanged. `POST /api/catalog/import/images` also replaces this temporary form when its restored archive contains the deterministically named scan. Its small JPEG thumbnail (see `decisions.md`'s "Card Thumbnails") is derived at the same filename under that set's sibling `thumbnails/` folder — no separate column tracks it. Thumbnail creation is a separate refresh job, so a newly-downloaded scan can briefly lack its derived thumbnail until that job catches up. This is normally the canonical English scan and the stable identifier collection export-import matches by — never resolved by viewer language, unlike `image_path_fr`. Deck export/import instead identifies cards by `(set_code, card_number)`, so scan-file renames do not invalidate deck files. For a dedicated `Energies` row whose English scan cannot be obtained but whose French scan is present, it instead holds that French path, so the card remains displayable and exportable rather than pending. |
| image_path_fr | TEXT | `NULL`-able. French scan, downloaded from the DATA/ French grid HTML the same way `image_path` is from the English one — not probed/guessed. Only ever `NULL` if the French grid had no resolvable image for this slot; every read-only "display" API response (Browse, Set detail, Collection, Deck detail, upgrade drafts — see `image_lang.py::resolve_image_path()`) substitutes this in for a French-language viewer when it's set, falling back to `image_path` otherwise. Collection export/import and public set-share endpoints deliberately keep using the canonical unresolved `image_path`; deck export/import carries no image path. `CardCatalogExportItem` (the full-catalog backup/restore export) is the one exception — it does carry `image_path_fr` so a re-import restores it. |
| image_embedding | ARRAY(FLOAT) | 512-dim, L2-normalized CLIP (`open_clip` ViT-B-32-quickgelu) image embedding of the card's full-res `image_path` scan, used by the Card Scan feature's image-similarity match (see `decisions.md`'s "Card Scan Recognition"). `NULL` until computed, and always `NULL` for a card whose `series = 'World Championships'` (WC/reprint sets are deliberately never embedded). Not indexed — matching is a cosine-similarity nearest-neighbor search, so every row's embedding is instead loaded into an in-memory `numpy` matrix at backend startup and rebuilt after any refresh step that adds cards/images. |
| source_url   | TEXT    | The pokecardex scan-CDN URL this card's English standard image was downloaded from, captured verbatim from the DATA/ grid HTML — the same URL also lives on this card's `standard` `card_catalog_variants` row (`source_url_en`), kept here too as the fallback `catalog_refresh/image_scraper.py` uses if that row is ever missing. During HTML import it is also the stable identity used to reconcile an already-imported row when the URL-derived `card_number` corrects an earlier bad alt-derived number; the query string is ignored for that match, so a CDN presentation-param change does not duplicate a card. |
| supertype    | TEXT    | Pokémon, Trainer, or Energy. Not in the DATA/ HTML itself — read from an optional third column on `{code}_rarity.txt` (`id,rarity,supertype`); `NULL` for any set whose `rarity.txt` hasn't been updated to carry it yet. |
| rarity       | TEXT    | e.g. "Common", "Rare" — from `{code}_rarity.txt`'s second column, matched to this card's row position in the grid HTML (not by parsing/padding the CSV's own `id` column, since its zero-padding width varies per set). |
| card_count   | INTEGER | Total cards in this set (the header HTML's "N cards" badge) — a set-level fact, denormalized onto every card row the same way `set_name`/`set_code` already are |
| release_date | DATE    | The set's release date, parsed from the header HTML's release-date text, denormalized the same way as `card_count` |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`)                              |

**Note on set logos:** no column stores a set's logo/symbol image path — like `thumbnail_path` (see `decisions.md`'s "Card Thumbnails"), it's derived at read/serve time from `series`/`set_code` (`backend/data/<series>/<set_code>/{set_code}_logo_EN.png` / `_logo_FR.png` / `_symbol.png`, downloaded straight from the URLs in that set's own header HTML — see `decisions.md`'s "Set Logos"). `GET /api/catalog/sets` computes and returns `logo_path`/`logo_path_fr`/`symbol_path` for the frontend to build `/card-images/{path}` URLs from; not guaranteed to exist on disk (a logo that never resolved), same as before.

**Note on `GET /api/catalog/sets`:** `card_count`/`release_date`/`series`/`set_name_fr` are aggregated per `(set_code, set_name)` group (`MIN(release_date)`, `MAX(card_count)`, `MAX(series)`, `MAX(set_name_fr)`) rather than assumed identical across every row, matching the pattern the endpoint already used for the old scraped data — even though the DATA/-import pipeline writes the same value onto every row in a set today, aggregating keeps the query correct if that ever isn't true (e.g. a stray outlier row). The endpoint resolves its returned `set_name` by viewer language and adds `series_display_name` from `DATA/<series>/name.txt`; `series` itself remains the raw grouping key. It orders sets newest-first by release date except that every `World Championships`/WDC set is placed after the Scarlet & Violet sets, keeping WDC prints as one trailing group in the Sets page and every set picker. There's no `category` field any more — `series` (the literal DATA/ folder name) *is* the Sets page's grouping now, no separate derived bucket to keep in sync.

`completion_percent` is computed per requesting user from matching catalog cards and positive owned print quantities. `rarity` is an optional repeated exact raw-rarity selection. `variant_type` accepts repeated catalog print types: each existing selected print participates once, and ownership requires positive quantity for that exact print. Multiple selected prints are counted independently, including when they belong to the same card. With `variant_type`, all numbering is included (including secrets and non-numeric promos); empty rarity selection means all rarities. Rarity filters apply equally to sets with only “No Rarity” cards. No matching cards returns `completion_percent: null`, displayed as N/A with an explanatory tooltip; a nonempty selection with nothing owned returns 0%.

Legacy callers omitting `variant_type` retain normal-numbering completion when no rarity is supplied; selecting rarities includes all numbering. The legacy `reverse=true` flag counts all catalog print tiles with exact positive print ownership, and is restricted to the selected prints when `variant_type` is supplied. `GET /api/catalog/variant-types` returns non-standard print types present anywhere in the catalog; the main completion selector adds Standard first and offers ALL variants using `reverse=true` with no exact `variant_type`. This selection includes every existing print across all numbering, with the current rarity selection.

**Note on uniqueness:** `(set_code, card_number)` is *not* a reliable unique key — some sets reuse "0"/unnumbered slots for multiple Energy cards, and a few promo numbers were reused across different cards. `image_path` is the one field guaranteed unique, so it's the DB unique constraint; `html_import.py` matches/upserts rows by `(set_code, card_number)` instead, which is unique enough within one import run since it walks the grid HTML in order.

**Missing-card intervals API:** `GET /api/catalog/missing-intervals` is a read-only, current-user-scoped projection used by the Missing cards page; it adds no tables or columns. It accepts repeated raw `rarity` values and optional `variant_type` for one catalog-supported print type, including Standard and special prints. Unknown types return HTTP 422. The legacy `reverse=true` parameter remains an alias for plain Reverse when no explicit type is supplied. It considers numeric `card_number` values only, groups missing values by set, and returns inclusive `start_number`/`end_number` ranges plus the set symbol path. It also returns sorted `missing_numbers`, `owned_numbers`, and `excluded_numbers` arrays describing exact per-number states: these correspond to anchor, stop, and bridge states respectively. Numbers outside all three arrays are absent from the set’s numeric catalog. With `rarity`, a missing matching-rarity ID is an interval anchor; an owned matching-rarity ID is a stop; an unselected-rarity ID can bridge only between anchors. It cannot create an interval by itself, which keeps a set with no missing selected rarities out of the result. With `reverse=false`, a selected catalog row is owned when the user owns any of its variants. With a requested print type, only catalog cards with that exact `card_catalog_variants` print are considered, and ownership requires a positive quantity in the matching `card_variant_quantities` row. Other prints do not satisfy ownership. When more than one selected row has the same number, the number remains missing until every matching row is owned.

**Search/filter indexes:** a plain btree index on `name` and on `set_code` (not `set_name`, which has no index of its own). Name search itself doesn't use the plain `name` index — it filters a punctuation-stripped expression with a leading-wildcard `ILIKE`, served instead by a `pg_trgm` GIN index on that same expression (`ix_card_catalog_stripped_name_trgm`). A plain btree index also exists on `rarity` and `supertype`. See `decisions.md`'s "Card Catalog Search Indexing" entry.

**World Championship Deck (WDC) sets (`set_code` matching `WC22`-`WC25` so far):** no longer a special case at all — they're just ordinary set folders under `DATA/World Championships/`, imported by the same `html_import.py` pipeline as every other set, with `series = "World Championships"`. See `decisions.md`'s "World Championship Deck Sets" for the history of the old, much more involved pokecardex-page-matching pipeline this replaced.

---

### `card_catalog_variants` — which print variants exist for a catalog card

One row per print variant a specific catalog card actually comes in — `standard` always, plus `reverse`, ball-pattern, holo-finish, non-holo, stamped, staff, prize, and other special prints whenever that set's grid HTML shows one. A variant type here is a normalized value, not a column, specifically so a future set introducing yet another pattern needs no schema change, only new rows.

**Display order:** variants are always returned and shown as Standard → Reverse → Reverse Poké Ball → the other balls (Friend, Love, Dusk, Quick, Rocket) → Reverse Master Ball → other special prints ordered by source version ID — never by insertion `id` or alphabetically. The single source is `backend/domains/shared/variant_order.py` (`ALL_VARIANT_TYPES`). The `CardCatalog.variants`/`Card.variant_quantities` relationships `ORDER BY` it via a SQL `CASE`, and endpoints that return bare type lists (`GET /api/catalog/variant-types`, `GET /api/cards/filter-options`'s `owned_variant_types`) sort by it too. The frontend mirrors it in `card.model.ts`'s `VariantType`/`VARIANT_LABELS` key order (e.g. the Set detail checklist's columns). An unknown future type sorts last until it's added there.

| Column       | Type    | Notes                                                              |
|--------------|---------|-----------------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                         |
| card_catalog_id | INTEGER | FK → `card_catalog.id`, `ON DELETE CASCADE`                     |
| variant_type | TEXT    | One of: `standard`, `reverse`, `reverse_pokeball`, `reverse_friendball`, `reverse_loveball`, `reverse_duskball`, `reverse_quickball`, `reverse_rocketball`, `reverse_masterball`, and the special print types listed in [variant-audit.md](variant-audit.md) — listed in display order |
| source_url_en | TEXT   | This variant's scan CDN URL, captured verbatim from the DATA/ English grid HTML (`catalog_refresh/html_import.py`). NULL if that language's grid had no entry for this variant. |
| source_url_fr | TEXT   | Same as `source_url_en`, from the French grid HTML. |
| image_path_fr | TEXT   | Relative path under `backend/data/` to this variant's downloaded French scan. Always `NULL` for `standard` — that print's own FR/US scans live on `card_catalog.image_path_fr`/`image_path` instead, not in this table. |
| image_path_us | TEXT   | Same as `image_path_fr`, for the US/English scan. Downloaded independently, not as a fallback of the other — pokecardex hosts FR and US scans as genuinely separate assets, and a variant can exist in one language's scan set without the other. |

**Unique constraint:** `(card_catalog_id, variant_type)`.

**Every row here, `standard` included, is written directly by `catalog_refresh/html_import.py`** — a card slot's grid HTML shows one `<img>` per variant it has (a "Standard"/"Reverse"/"Reverse (Pokéball)"/"Holo Cosmos"/stamped-print/... toggle whose every state is present in the static DOM, not just the active one), each with its own scan CDN URL keyed by a `versionId` segment (absent for `standard`). `html_import.py` parses all of them and upserts one row per variant found, with that variant's `source_url_en`/`source_url_fr` — no probing or guessing, and no live network call. See `decisions.md`'s "Reverse Holo Variant Types".

**Images downloaded uniformly by `catalog_refresh/image_scraper.py::scrape_images()`**, with no distinction between `standard` and any other `variant_type` beyond where the result is stored: `standard`'s bytes land on `card_catalog.image_path`/`image_path_fr` (see that table above), every other variant's on this row's own `image_path_us`/`image_path_fr`. Runs across every set on each refresh, not just newly-added ones, and only requests a URL this table already has on file. This table drives which quantity inputs the Collection page shows for a given card, and which variant image renders where — see `card_variant_quantities` below and `features.md`'s "Add to collection"/"Card detail view".

---

### `cards` — your collection

Which catalog cards you own. One row per catalog card you've added to your collection — how many of each print variant (standard, reverse, reverse Poké Ball, reverse Master Ball) you own lives on `card_variant_quantities` below, not here. Collections are siloed per user — see "Multi-user Data Ownership" in `decisions.md`.

| Column       | Type    | Notes                                                      |
|--------------|---------|-------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                |
| user_id      | INTEGER | FK → `users.id`, `NOT NULL`. Whose collection this row belongs to — every `cards` API endpoint scopes reads/writes to the authenticated user's own `user_id`. |
| catalog_id   | INTEGER | FK → `card_catalog.id`. One collection row per catalog card *per user* (`(user_id, catalog_id)` is the unique constraint, not `catalog_id` alone) — two different users can each independently own the same catalog card. |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`)                       |

Card name, set, image, and `supertype` all come from the joined `card_catalog` row — `cards` no longer duplicates them. This replaces the earlier design where `cards` was its own standalone catalog with a `card_id`/`name`/`series` of its own.

**Migrating `user_id` in from `NULL`:** existing rows predate the multi-user migration and were backfilled onto a chosen owner manually, per-environment, via `backend/scripts/list_users.py` + `backend/scripts/assign_owner.py` rather than a migration hardcoding an id — see `decisions.md`'s "Multi-user Data Ownership". `user_id` was added nullable in one migration, backfilled by hand, then locked to `NOT NULL` with the real `(user_id, catalog_id)` unique constraint in a second migration once every environment was confirmed backfilled.

A `cards` row exists only while at least one of its `card_variant_quantities` rows has `quantity > 0` — the last variant dropping to 0 deletes both that variant row and the parent `cards` row (mirrors the old `quantity` "min 1" rule, now enforced by row presence instead of a column value). Adding the card back afterward creates a fresh `cards` row, same as adding any never-owned card.

---

### `card_variant_quantities` — how many of each print variant you own

One row per (owned card, variant type) actually held — e.g. owning 2 standard-print and 1 reverse-Master-Ball copy of the same card is two rows, not one row with split counters. Replaces the old flat `cards.quantity`/`wdc_quantity`/`reverse_quantity` columns — see `decisions.md`'s "Reverse Holo Variant Types" for why this was normalized instead of adding more fixed columns.

| Column       | Type    | Notes                                                      |
|--------------|---------|-------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                |
| card_id      | INTEGER | FK → `cards.id`, `ON DELETE CASCADE`                        |
| variant_type | TEXT    | Same value set as `card_catalog_variants.variant_type` above. The Collection/card-detail UI only offers a variant here if the card's `card_catalog_variants` includes it. |
| quantity     | INTEGER | Copies owned of this specific variant. Min 1 while the row exists — a variant dropping to 0 deletes its row rather than being stored as a zero (see `cards` above). |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`)                       |

**Unique constraint:** `(card_id, variant_type)`.

**Indexes:** in addition to the unique constraint above (composite, `card_id` first), a plain btree index on `card_id` alone (`ix_card_variant_quantities_card_id`) — needed because the Collection page's `GET /api/cards`/`GET /api/cards/search` load every owned card's variant quantities via a `selectinload` batched by `card_id` (see "Computed Values" below), which the composite unique constraint can't serve as efficiently as a dedicated index.

**API response only, not a DB column:** `CardOut.variants[]` (`GET /api/cards`) additionally carries each variant's `image_path_fr`/`image_path_us`, looked up from the sibling `card_catalog_variants` row for that `variant_type` (`backend/routers/cards.py::_variant_out_with_images`) rather than stored redundantly here — lets the Collection page render a specific owned variant's own scan (e.g. when its owned-variant filter is active) instead of always the standard print. `null`/`null` for `standard` (which has no `card_catalog_variants` scan of its own — see that table above) and for any variant not yet scraped.

**Total owned for a card** (used everywhere the old `cards.quantity` was — Sets page completion, "owned" badges, deck availability, export) = `SUM(quantity)` across a card's `card_variant_quantities` rows. Deck allocation (`deck_cards`) still draws from this summed total, not a specific variant row — see "Computed Values" below; making deck allocation itself variant-aware is deferred, see `ideas.md`.

**Note on additive adds:** adding more copies of a variant (single add, bulk add, or import) adds to that variant row's `quantity` rather than overwriting. Editing an owned variant sets `quantity` to an absolute value directly instead.

---

### `decks` — named decks you've built

Decks are private, per-user — see "Multi-user Data Ownership" in `decisions.md`. Only the Combat Log's deck pickers can see/select decks belonging to a different user (read-only, name/type/owner only — see `GET /api/decks/combat-options` in `decisions.md`'s endpoint list).

| Column       | Type    | Notes                              |
|--------------|---------|------------------------------------|
| id           | SERIAL  | Primary key, auto-increment        |
| user_id      | INTEGER | FK → `users.id`, `NOT NULL`. The deck's owner — backfilled the same way as `cards.user_id` above. |
| name         | TEXT    | Deck name. Unique *per owner* (`(user_id, name)`, not `name` alone) — two different users can each name a deck the same thing. |
| description  | TEXT    | Optional notes                     |
| deck_type    | TEXT    | `normal` or `phantom`. Defaults to `normal`. Set at creation, not editable afterward — see "Copy a deck", which always preserves the source deck's type. A `phantom` deck is a read/write want-list — see "`phantom` decks" under `deck_cards` below and `features.md`'s "Deck Management" |
| has_wdc_cards | BOOLEAN | `true` if any of the deck's cards belong to a WDC catalog set (`card_catalog.series = 'World Championships'`). A display-only tag, not a deck type — see `features.md`'s "WDC tag". Recomputed by the application (`routers/decks.py::_recompute_has_wdc_cards`) after every `deck_cards` mutation for the deck (add/remove/import/copy/paste), not stored per-card. Defaults to `false`. |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`) |

---

### `deck_cards` — which cards are in which deck

Join table between `decks` and either `cards` (owned copies, for `normal` decks) or `card_catalog` directly (for `phantom` decks — see below), with a quantity.

| Column            | Type    | Notes                                             |
|-------------------|---------|---------------------------------------------------|
| id                | SERIAL  | Primary key                                       |
| deck_id           | INTEGER | FK → decks.id                                     |
| card_id           | INTEGER | FK → cards.id, nullable. Set for `normal` deck rows; `NULL` for `phantom` deck rows. |
| catalog_id        | INTEGER | FK → card_catalog.id, nullable. Set for `phantom` deck rows only; `NULL` for `normal` deck rows. Lets a phantom deck reference a card directly from the catalog even when the user owns zero copies of it — see "`phantom` decks" below. |
| quantity_in_deck  | INTEGER | How many copies of this card are in this deck (or, for a phantom row, how many are wanted) |
| poster_slot       | SMALLINT | `0`/`1`/`2` when this row is one of the deck's up to-3 user-picked "poster" cards (see `features.md`'s "Poster cards"); `NULL` otherwise (nearly every row). Lives on the row itself rather than a separate table/array column, so deleting the row (removing the card from the deck) automatically frees its poster slot too, with no extra cleanup needed. |

**Constraint:** `CHECK` that exactly one of `(card_id, catalog_id)` is set, enforcing the split above at the DB level.

**Unique constraints:** `(deck_id, card_id)` where `card_id IS NOT NULL`, and `(deck_id, catalog_id)` where `catalog_id IS NOT NULL` (two partial unique indexes) — a card appears at most once per deck row either way; quantity handles copies. A third partial unique index, `(deck_id, poster_slot)` where `poster_slot IS NOT NULL`, enforces at most one row per poster slot per deck.

**Indexes:** in addition to the two partial unique indexes above (both composite, `deck_id` first), a plain btree index on `card_id` alone (`ix_deck_cards_card_id`) — needed because the Collection page's allocated/decks-per-card lookups (see "Available quantity"/"Allocated-decks breakdown" below) filter by `card_id` without `deck_id`, which the composite indexes can't serve efficiently.

### `phantom` decks

A `phantom` deck (`decks.deck_type = 'phantom'`) is a want-list: "which of this decklist's cards do I already own, and how many am I still missing." Its `deck_cards` rows reference `card_catalog` via `catalog_id` instead of an owned `cards` row via `card_id`, which is what lets it list cards the user owns zero copies of (a `cards` row can't exist with zero total quantity — see `cards`'s note on `card_variant_quantities` above).

Because phantom rows never populate `card_id`, they fall outside every check that sums `deck_cards.quantity_in_deck` by `card_id` — the 60-card total, the 4-copy-per-card cap, and the over-allocation/availability check (see "Business Rules" below) — by construction, with no explicit bypass needed in that math. The same reasoning is why deleting an owned card (`DELETE /api/cards/{id}`, blocked while allocated in any deck) is unaffected by a card also appearing in a phantom deck — a phantom row was never "allocated" from that `cards` row in the first place.

**Owned vs. wanted (computed, not stored):** for a given phantom deck row, "owned" = the user's total quantity (SUM across `card_variant_quantities`) where `cards.catalog_id = deck_cards.catalog_id` (`0` if no such row exists), compared against `quantity_in_deck` ("wanted"). "Missing" = `max(0, wanted - owned)`. Computed at query/display time, the same as the other Computed Values below — not stored on `deck_cards`.

**Available (computed, not stored):** also shown alongside "owned" for a phantom row — the same owned `cards` row's quantity minus whatever's already allocated (`card_id`-linked) to the user's other normal decks, i.e. the "Available quantity" computed value below applied to that catalog card. `0` if the card isn't owned at all. Stricter than "owned": a card can be fully owned yet have 0 available if every copy is already locked into a real deck. Used both to display an "available" figure next to "owned" and to filter the "without the available" deck export mode below.

**Allocated-decks breakdown (computed, not stored):** alongside "available", the API also returns which specific normal decks are holding the owned card's allocated copies — `[{deck_id, deck_name, quantity_in_deck}, ...]`, one entry per deck currently holding at least one copy (grouping the same `card_id`-linked `deck_cards` rows summed for "Available" above, but by deck instead of collapsing to a total). Empty when nothing is allocated elsewhere (i.e. `available == owned`). See `features.md`'s "Phantom decks" for how this surfaces on screen (a hover tooltip on the "available" figure).

**`GET /api/catalog/{catalog_id}/deck-usage`:** the same allocated-decks breakdown, plus a phantom-decks breakdown, keyed by `catalog_id` instead of `card_id` so it can be called from any card detail context (Browse, Set detail, Deck detail's card click) and not just an already-owned `cards` row. `allocated_decks` looks up the current user's own `cards` row for that `catalog_id` (if any) and returns the same normal-deck breakdown as above (empty if unowned). `phantom_decks` is a separate `catalog_id`-linked lookup restricted to the current user's own `phantom` decks — populated regardless of whether the card is owned, since phantom rows reference `card_catalog` directly (see "`phantom` decks" above). Powers the card detail modal's "Used in decks"/"Wanted in phantom decks" sections — see `features.md`'s "Card detail view".

Populated by pasting a TCGplayer/PTCGL or Cardmarket-format decklist, reusing the Decklist Converter's parsing/matching (`backend/decklist_convert.py`) — see `features.md`'s "Deck Management". Lines that don't match a `card_catalog` row are dropped, same as the Converter's own "unmatched" handling.

**Single-pool allocation:** every collection card's copies are one plain pool — available = total quantity minus total allocated (`SUM(deck_cards.quantity_in_deck)` across all decks for that card). There is no WDC/regular split any more (see the removed "WDC allocation-priority rule" this replaces, in `decisions.md`'s "World Championship Deck Sets") — a deck's cards are just a plain quantity draw against that pool, regardless of `deck_type`.

---

### `collection_history` — audit log of collection changes

One row per change to a `cards` row's ownership, per variant: creation, quantity increase, quantity decrease, or removal of a specific `card_variant_quantities` row. Written automatically by the API whenever a change happens — never edited by the user. Rows are never deleted (no "clear history" action).

| Column       | Type    | Notes                                                                 |
|--------------|---------|------------------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                            |
| user_id      | INTEGER | FK → `users.id`, `NOT NULL`. Whose collection this entry belongs to — needed because `catalog_id` alone (shared reference data) can no longer identify whose collection changed once the same catalog card can be owned independently by multiple users. Backfilled the same way as `cards.user_id` above. |
| catalog_id   | INTEGER | FK → `card_catalog.id`. Not unique — a card can have many history rows. |
| variant_type | TEXT    | Which `card_variant_quantities.variant_type` this entry is about (`standard`, `reverse`, `reverse_pokeball`, `reverse_masterball`). |
| action        | TEXT   | One of: `added`, `increased`, `decreased`, `removed`                    |
| source        | TEXT   | One of: `manual`, `import` — distinguishes single actions from a bulk import |
| old_quantity | INTEGER | That variant's quantity before the change. `NULL` for `added`.         |
| new_quantity | INTEGER | That variant's quantity after the change. `NULL` for `removed`.        |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`)                                  |

**Action semantics** (all scoped to one `(catalog_id, variant_type)` pair — adding a card in two variants at once, e.g. 2 standard + 1 reverse, writes two `added` rows, not one):
- `added` — a new `card_variant_quantities` row was created for this variant (first copy of this card/variant added, manually or via import)
- `increased` — an existing variant row's quantity went up (add-to-collection on an already-owned card/variant, a manual quantity edit, or an import that replaces with a higher quantity)
- `decreased` — an existing variant row's quantity went down (manual quantity edit, or an import that replaces with a lower quantity)
- `removed` — a variant row was deleted entirely (dropped to 0, or the whole card removed via "Delete a card")

Card name, set, and image for display are joined from `card_catalog` at query time, same as `cards`.

---

### `deck_history` — audit log of deck changes

One row per change to a deck: creation, rename, description edit, copy, or a card being added/quantity-changed/removed within it. Written automatically by the API whenever a change happens — never edited by the user. Deleted automatically when its deck is deleted (`ON DELETE CASCADE`) — there's no way to view history for a deck that no longer exists.

| Column       | Type    | Notes                                                                 |
|--------------|---------|------------------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                            |
| deck_id      | INTEGER | FK → `decks.id`, `ON DELETE CASCADE`                                   |
| action        | TEXT   | One of: `created`, `renamed`, `description_changed`, `copied`, `card_added`, `card_quantity_changed`, `card_removed` |
| detail       | TEXT    | Card name (for card actions) or a free-text note (e.g. source deck name for `copied`) |
| old_value    | TEXT    | Previous name/description/quantity as text, where applicable. `NULL` for `created`, `copied`, `card_added` |
| new_value    | TEXT    | New name/description/quantity as text, where applicable. `NULL` for `card_removed` |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`)                                  |

---

### `deck_upgrade_drafts` — saved "what if" proposed changes to a Normal deck

A named, persisted diff against a `normal` deck's current cards — proposed adds/removes that aren't applied to the deck until explicitly committed (see "Deck Upgrade Drafts" in `features.md`). Restricted to `normal` decks only: `phantom` decks already are an unallocated want-list, so a draft on top of one would be redundant.

| Column       | Type    | Notes                                                                 |
|--------------|---------|------------------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                            |
| deck_id      | INTEGER | FK → `decks.id`, `ON DELETE CASCADE`. Must reference a `deck_type = 'normal'` deck — enforced at the API level, not a DB constraint (same pattern as other cross-column rules in this schema). |
| name         | TEXT    | Required. Unique per `deck_id` (a deck can have several drafts, e.g. "Budget upgrade", "Meta upgrade", but not two with the same name). |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`) |
| updated_at   | TIMESTAMPTZ | Bumped whenever the draft's cards change (entries added/removed/edited, or a paste/JSON diff regenerates them) |

Deleted automatically when its deck is deleted (`ON DELETE CASCADE`), and deleted explicitly once successfully applied to the deck (see "Apply a draft" below) — a draft doesn't outlive the change it represents.

**Deck export/import:** a Normal deck's drafts are included in its JSON export (single-deck and "Export all decks", see `features.md`'s "Export a deck") as a `drafts` array, `{ name, entries: [...] }` per draft (entries as `deck_upgrade_draft_cards`' signed-delta shape — see below), omitted entirely for a deck with no drafts. Importing a deck (single or bulk) recreates any `drafts` in the file as new `deck_upgrade_drafts`/`deck_upgrade_draft_cards` rows on the newly created deck — a `drafts` entry on a non-Normal deck (or resulting in an invalid quantity, see below) rejects the whole import, same all-or-nothing semantics as the rest of deck import.

---

### `deck_upgrade_draft_cards` — the proposed add/remove lines within a draft

One row per catalog card touched by a draft, expressed as a single signed delta rather than separate add/remove rows — simpler to reason about (a card either needs more copies or fewer, never both within the same draft) and matches how a pasted-decklist diff naturally comes out (see below).

| Column       | Type    | Notes                                                                 |
|--------------|---------|------------------------------------------------------------------------|
| id             | SERIAL  | Primary key, auto-increment                                          |
| draft_id       | INTEGER | FK → `deck_upgrade_drafts.id`, `ON DELETE CASCADE`                   |
| catalog_id     | INTEGER | FK → `card_catalog.id` — the proposed card, same as `deck_cards.catalog_id`/`cards.catalog_id` join everywhere else |
| quantity_delta | INTEGER | Nonzero. Positive = propose adding this many more copies than the deck currently holds of this card (`0` current if the card isn't in the deck yet); negative = propose removing this many. `UNIQUE(draft_id, catalog_id)` — at most one entry per card per draft. |

**Baseline quantity** for a draft card = the deck's current `deck_cards.quantity_in_deck` for that `catalog_id` (`0` if not currently in the deck). **Resulting quantity** (shown in the modal's "Result" column, see `features.md`) = `baseline + quantity_delta`, and is validated to stay within `0`–`4` (Basic Energy unlimited, same as `deck_cards`) at the time the entry is added/edited — a negative delta can't push the result below `0` (i.e. can't propose removing more copies than the deck currently has of that card).

**Availability (computed, not stored):** shown per entry as an "owned & available" badge, based on the same "Available quantity" computed value as everywhere else (total quantity − allocated across all decks, which already includes this deck's own current allocation of the card) — minus one further copy, reserved for the binder (classeur) rather than free for this deck, floored at `0` (same "reserve singles" rule the export modes below use, generalized: it's always one copy out of whatever's free that's held back, not just when that figure happens to be exactly `1`). A positive-delta entry is flagged as satisfiable when `quantity_delta ≤` that reserved-adjusted available figure; unlike a live deck add, this is a display check only — a draft never reserves or locks collection copies, so the figure can drift (e.g. another deck claims the same copies) between when the draft was saved and when it's applied.

Populated three ways (see `features.md`): pasting a TCGplayer/PTCGL or Cardmarket-format decklist, pasting/uploading a deck-export JSON, or adding/removing individual cards via search — all three reduce to the same diff against the deck's current `deck_cards`: a card in the pasted/target list at a higher quantity than the deck currently holds becomes a positive-delta entry (for the difference); a card the deck currently holds that's absent or lower in the pasted/target list becomes a negative-delta entry; a card unchanged between the two isn't stored as an entry at all.

**Missing-cards export (computed, not stored):** a draft can be exported as a plain TCGplayer/Cardmarket decklist of just what it still needs (see `features.md`'s "Export the cards a draft still needs"), reusing the same shortfall logic as the phantom deck's "missing"/"not_available" want-list export modes (see "Owned vs. wanted" and "Available" above), applied to positive-delta entries instead of `deck_cards.quantity_in_deck`:
- **"full" mode:** keeps every positive-delta entry at its full `quantity_delta`, ignoring owned/available entirely
- **"missing" mode:** keeps positive-delta entries where `owned < quantity_delta`, exporting `quantity_delta - owned`
- **"not_available" mode:** keeps positive-delta entries where `available < quantity_delta`, exporting `quantity_delta - available`
- **"reserve_singles" mode:** same as "not_available", except one further copy is subtracted from `available` (floored at `0`) before the comparison/subtraction above — one owned copy is always assumed reserved in the binder for set completion rather than free for this deck, however many are otherwise available
- Negative-delta entries are never included in any mode — there's nothing to acquire for a proposed removal.

**Combined draft export pools demand (computed, not stored):** the same four modes above are also available across *multiple* drafts at once, possibly from different decks (`POST /api/drafts/export/text`, `{ draft_ids: number[] }` — see `features.md`'s "Combined draft export"). Rather than running the single-draft shortfall logic once per draft, every selected draft's positive-delta entries for a given `(catalog_id, variant_type)` are summed into one pooled `quantity_delta` first, and owned/available for that card is looked up and compared only once against that pooled total. This matters because "owned"/"available" are already user-global, not per-deck (see "Availability" above) — checking each draft independently would let the same owned copy satisfy more than one draft's shortfall for the same card; pooling first means it's only counted once, however many selected drafts want that card. "reserve_singles" mode likewise reserves one copy out of the pooled total's availability, not one copy per draft.

**Apply a draft:** for each entry, applies the same add/update/remove-card-in-deck operation `deck_cards` already exposes (see `features.md`'s "Update a card's quantity in a deck"/"Remove a card from a deck"), run against the deck's *current* state in one transaction — so it re-validates the normal deck-building rules (60-card total, 4-copy cap, availability, including the reserve-singles rule above) at apply time rather than trusting whatever was true when the draft was created. All-or-nothing: if any entry now fails (e.g. a proposed add's card is no longer available, or applying would exceed 60), the whole apply is rejected with an error naming the offending card, and the draft is left untouched for editing. On success, every entry's card-add/update/remove is logged to `deck_history` the same as if done manually, and the draft row itself is deleted (see `deck_upgrade_drafts` above) — applying consumes the draft.

---

### `combats` — logged results of deck-vs-deck games

One row per game played between two decks. Each side's player is a real registered account — an FK into the local `users` shadow table above, not free text.

| Column       | Type    | Notes                                                              |
|--------------|---------|---------------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                         |
| deck_a_id    | INTEGER | FK → `decks.id`. The first deck in the matchup.                     |
| player_a_id  | INTEGER | FK → `users.id`. Whoever played `deck_a_id`.                        |
| deck_b_id    | INTEGER | FK → `decks.id`. The second deck in the matchup.                    |
| player_b_id  | INTEGER | FK → `users.id`. Whoever played `deck_b_id`.                        |
| winner       | TEXT    | `a` or `b` — which side won.                                        |
| loser_score  | INTEGER | Prize cards the loser still had left to take when the game ended, `1`–`6` (standard Pokémon TCG prize count; `0` isn't allowed — that would mean the loser also took every prize). The winner's score is always implicitly `0` (they took all their prizes) and isn't stored separately. Defaults to `1` in the form. |
| played_at    | TIMESTAMPTZ | The day the game was actually played — only the date matters, the UI only exposes a date picker (no time), so this is always stored at midnight UTC. Defaults to the current date when logging a combat, but user-editable (both at creation and later) — unlike `created_at` below, this reflects real-world game time, not row-insert time, so a combat played earlier and logged late can still sort correctly. Column stays a full timestamp (not a `DATE`) since nothing else about this app's schema needs date-only precision and a plain timestamp keeps ordering/comparison consistent with every other `_at` column here. |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`), never user-editable — pure bookkeeping, same convention as every other `created_at` in this file. |
| deck_a_snapshot | JSON | A frozen card list for `deck_a_id` at the moment it was attached to this combat: a JSON array of `{card_id, quantity_in_deck, name, set_name, image_path, supertype}`, one entry per `deck_cards` row the deck had at that time (mirrors `DeckCardOut`, minus the collection-relative `id`/`available` fields, which wouldn't stay meaningful in a frozen copy). Not nullable — always populated on insert/import, and by the backfill migration for combats logged before this column existed (backfilled from each deck's contents *at migration time*, the closest available approximation for old rows). |
| deck_b_snapshot | JSON | Same shape as `deck_a_snapshot`, for `deck_b_id`. |

Either deck FK may point at the same deck as the other (a deck can play itself), and a deck can appear in any number of combats — no uniqueness constraint. `player_a_id` and `player_b_id` may also be the same user (someone logging a solo test game against themselves) — no uniqueness constraint there either. Neither deck row is affected by being logged in a combat (no cascading effect on `deck_cards`/availability); this table is purely a results log. There's no separate combat-history audit table — the `combats` row itself is the record, and it's editable/deletable directly (see `features.md`'s "Combat Log"). A player must already have a local `users` row (i.e. have logged into this app at least once) to be picked as either side — see `features.md`. The combat list is ordered by `played_at` (newest first), not `created_at`, so editing a combat's date also moves it in the list.

Unlike `cards`/`decks`, `combats` and its two FKs are deliberately **not** siloed per user — logging a combat can reference any user's deck (read-only) alongside any registered player, since a combat inherently involves two potentially-different accounts. See "Multi-user Data Ownership" in `decisions.md`. This does mean `decks.name` is no longer globally unique (see `decks` above), so `POST /api/combats/import-all`'s deck lookup by name (below) now also needs the deck owner's email to disambiguate.

`deck_a_snapshot`/`deck_b_snapshot` are taken once, at the moment each deck reference is set — not a live view — so editing the referenced deck's cards afterward doesn't change what an already-logged combat shows. Editing a combat's `deck_a_id`/`deck_b_id` to point at a *different* deck re-snapshots that side from the new deck's current contents (see `features.md`); editing any other field of a combat leaves both snapshots untouched.

---

### `purchases` — a personal purchase log ("What I Paid")

One row per purchase entry (e.g. a booster box, an ETB, a single card) — a simple spend log, not linked to any specific `card_catalog`/`cards` row, since a purchase (e.g. a booster box) doesn't map to specific cards obtained. Private per user, same as `cards`/`decks` — see "Multi-user Data Ownership" in `decisions.md`.

| Column       | Type    | Notes                                                              |
|--------------|---------|-----------------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                         |
| user_id      | INTEGER | FK → `users.id`, `NOT NULL`. Whose purchase log this entry belongs to — every `purchases` API endpoint scopes reads/writes to the authenticated user's own `user_id`. |
| product_name | TEXT    | Free text, e.g. "Booster box - Prismatic Evolutions"                |
| price        | NUMERIC(10,2) | Total amount paid for this entry (not a per-unit price — buying `quantity` boosters for a combined price is entered as one total). No currency column; the app assumes a single fixed currency for display. |
| quantity     | INTEGER | How many of the product this entry covers. Informational only — doesn't affect `price`, which is already the entry's total. Min 1, defaults to 1. |
| purchased_at | TIMESTAMP | The day the purchase was made — only the date matters (no time), same convention as `combats.played_at`: stored at midnight UTC, defaults to the current date but user-editable (both at creation and later) |
| source       | TEXT    | Optional, e.g. "Leboncoin", "Vinted", "Cardmarket", "Ultra Pro". Free text, not a fixed enum/lookup table — the form suggests those defaults plus every distinct `source` value already used by that user (autocomplete), and typing a new value just uses it, no separate management step. `NULL` for entries logged before this column existed or where left blank. |
| description  | TEXT    | Optional free text, e.g. condition notes, what was in a bundle, why the price was unusual. `NULL` if left blank. |
| sets         | TEXT[]  | Which specific sets (by `set_code`, e.g. `CRI`, `DRI`) the purchased card(s) belong to — not the broader `series` grouping. Defaults to `'{}'` (empty array) since a purchase (e.g. a booster box, or a bulk lot spanning sets) may not map to any single set. Picked via a multi-select sourced from `card_catalog`'s distinct `(set_code, set_name)` pairs; purely informational, no FK/referential integrity to `card_catalog`. |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`), never user-editable — pure bookkeeping |

Purchase list is ordered by `purchased_at` (newest first), not `created_at`, same reasoning as `combats`. No history/audit table — rows are directly editable/deletable, unlike `cards`/`decks` which log every change to `collection_history`/`deck_history`.

---

### `set_shares` — public, time-limited read-only links to a set's collection view

One row per share link a user has generated for one of their own sets (see `features.md`'s "Share a set"). Lets a non-user view a read-only snapshot of "which cards of this set do you own" via a public URL, without logging in — see `decisions.md`'s "Set Sharing" for why this is public/token-based rather than requiring the recipient to have an account.

| Column       | Type    | Notes                                                              |
|--------------|---------|-----------------------------------------------------------------------|
| id           | SERIAL  | Primary key, auto-increment                                         |
| user_id      | INTEGER | FK → `users.id`, `NOT NULL`. Whose collection this share reads from — every public share read is scoped to this owner's `cards` rows, same join `GET /api/catalog/sets/{set_code}` already does for the logged-in case. |
| set_code     | TEXT    | `NOT NULL`. Which set this link shows (`card_catalog.set_code`) — not an FK, same as `purchases.sets` and every other place a `set_code` is stored informationally rather than joined. |
| token        | TEXT    | Unique, `NOT NULL`. URL-safe random string (`secrets.token_urlsafe(24)`), the only thing identifying the share in its public URL — never the row's `id`, which would let anyone enumerate share links sequentially. |
| expires_at   | TIMESTAMPTZ | `NOT NULL`. Set at creation from the chosen duration (see `features.md`) — not extendable afterward; a new expiry means generating a new link. |
| revoked_at   | TIMESTAMPTZ | `NULL` until the owner manually revokes the link (see `features.md`'s "Manage share links"); once set, the link is dead regardless of `expires_at`. |
| created_at   | TIMESTAMPTZ | Set on insert (DB default `now()`)                                |

**Unique constraint:** `token`. **Index:** on `token` (the public endpoint's only lookup key) and on `user_id` (for "list my shares").

A share is **active** when `revoked_at IS NULL AND expires_at > now()` — the public endpoints (`GET /api/public/shares/{token}` plus its token-scoped image routes `.../images/{relative_path}`, `.../logo`, `.../symbol`) 404 for any other case (unknown token, expired, or revoked), without distinguishing which to the caller. Listing/revoking a share (`GET`/`DELETE /api/shares`, authenticated) is siloed per user like `cards`/`decks` — see "Multi-user Data Ownership" in `decisions.md`. There's no `set_shares` FK to `card_catalog`/`cards`: the public read recomputes "owned" at request time the same way the authenticated set-detail view does, so a share always reflects the owner's *current* collection, not a frozen snapshot from when the link was created.

---

### `shopping_lists` — saved shopping-round checklists

A named, persisted checklist for tracking which cards from a pasted decklist you've already secured (added to a seller's cart, received, etc.) while buying singles from multiple sellers at once — see `features.md`'s "Shopping Lists". Private per user, same as `cards`/`decks` — see "Multi-user Data Ownership" in `decisions.md`.

| Column     | Type    | Notes                                                      |
|------------|---------|-------------------------------------------------------------|
| id         | SERIAL  | Primary key, auto-increment                                |
| user_id    | INTEGER | FK → `users.id`, `NOT NULL`. Every endpoint scopes reads/writes to the authenticated user's own `user_id`. |
| name       | TEXT    | Required. Unique per owner (`(user_id, name)`, not `name` alone), same convention as `decks.name` |
| created_at | TIMESTAMPTZ | Set on insert (DB default `now()`)                       |
| updated_at | TIMESTAMPTZ | Bumped whenever a card's `quantity_owned` changes, or a paste adds/merges cards into the list |

---

### `shopping_list_cards` — parsed decklist lines within a shopping list

One row per distinct catalog card parsed into the list. Populated by pasting a TCGplayer/PTCGL or Cardmarket-format decklist into the list — reuses the Decklist Converter's exact parsing/matching (`backend/decklist_convert.py`, format auto-detected the same way — see `features.md`'s "Decklist Converter"). A pasted line that doesn't match any `card_catalog` row is silently dropped, the same "conversion/matching still proceeds for the rest of the list" policy the Converter itself uses for its own unmatched lines, except here the line isn't shown at all rather than shown with an "unmatched" badge — see `features.md`'s "Shopping Lists" for why (there's no raw name to track quantity against once it's decoupled from a real card).

**Deliberately not linked to the actual collection** (`cards`/`card_variant_quantities`): `quantity_owned` is a manual tally for this shopping round ("how many have I already secured/added to a cart"), not a reflection of what's actually in your collection — the buyer may own zero real copies of a card and still want to track how many they've queued up to buy across several sellers at once. This is the key difference from a `phantom` deck's want-list (see `deck_cards` above), which computes "owned" live from the real collection instead.

| Column           | Type    | Notes                                                      |
|------------------|---------|-------------------------------------------------------------|
| id               | SERIAL  | Primary key, auto-increment                                |
| shopping_list_id | INTEGER | FK → `shopping_lists.id`, `ON DELETE CASCADE`               |
| catalog_id       | INTEGER | FK → `card_catalog.id`                                      |
| quantity_needed  | INTEGER | How many copies the pasted decklist called for. Set from parsing, not directly user-editable in the UI — see "Pasting into an existing list" below for the one way it changes after creation |
| quantity_owned   | INTEGER | Manual tally of how many of `quantity_needed` have been secured so far this shopping round. Ranges `0..quantity_needed`, edited directly on the list's detail page. Defaults to `0` on creation. |
| created_at       | TIMESTAMPTZ | Set on insert (DB default `now()`)                       |

**Unique constraint:** `(shopping_list_id, catalog_id)` — a catalog card appears at most once per list; a re-paste merges into the existing row instead of duplicating it (below).

**Pasting into an existing list merges, the same way pasting into an existing deck does** (see `features.md`'s "Deck Management"): a parsed line matching a card already in the list adds its quantity onto that row's existing `quantity_needed` (`quantity_owned` is untouched); a parsed line for a card not yet in the list creates a new row at `quantity_owned = 0`. There's no way to lower `quantity_needed` from the UI short of removing the card from the list entirely.

**"Fully got"** = `quantity_owned == quantity_needed`. **"Missing"** = `quantity_needed - quantity_owned > 0`. Both computed at query/display time, not stored — used by the list-of-lists progress summary and the detail page's filter (see `features.md`).

**Unique/total card counts** (also computed, not stored): "unique" = the list's row count (`total_cards`, one per distinct catalog card); "total" = `SUM(quantity_needed)` across the list's rows (`total_quantity_needed`) — the same "N unique / M total" convention used everywhere else a decklist is summarized (Decklist Converter, deck paste previews, "Add to collection"/"Add to deck" toasts). Shown on both the list-of-lists tiles and the detail page header, alongside the "fully collected" progress figure above, which answers a different question (how far along the round is, not how big the list is).

---

## Relationships

```
card_catalog ──< card_catalog_variants
      1                    *
      │
      ├──< cards ──< card_variant_quantities
      1       1                 *
      │
      └──< cards ──< deck_cards >── decks
           1  1          *           1
```

A catalog card is owned at most once in your collection (as one `cards` row), with a `card_variant_quantities` row per print variant actually owned. An owned card can be in many decks. A deck can contain many cards.

---

## Computed Values (not stored, calculated at query time)

- **Total quantity** = `SUM(card_variant_quantities.quantity)` across a card's variant rows. See `card_variant_quantities` above.
- **Available quantity** = Total quantity − SUM of `deck_cards.quantity_in_deck` across all decks for that card. Each deck allocation also records its `variant_type`, allowing exact-print available quantities to be calculated separately.
- **Deck total cards** = SUM of `deck_cards.quantity_in_deck` for a given deck.

`CardOut` (`GET /api/cards`/`GET /api/cards/search`) exposes `allocated` (SUM of `quantity_in_deck`) and `allocated_variants` (the same sum keyed by `variant_type`). The Sets page's “don't count cards in a deck” toggle subtracts only the allocation for each displayed print; `GET /api/catalog/sets/{set_code}/missing/text`'s `exclude_deck_allocated` follows the same exact-print rule when a `variant_type` is selected.

Both `GET /api/cards` (unpaginated, used by `set-detail`/`gestion` — see `decisions.md`'s "Collection Page Server-Side Search") and `GET /api/cards/search` (paginated, the Collection page) compute "available quantity" and the allocated-decks breakdown for every owned card in the response, not just one — batched with two grouped queries covering every card in the result set, rather than querying per card, avoiding an N+1 (same category of fix as the Browse page's `display_name` precomputation above; see `decisions.md`). The allocation query groups by `(card_id, variant_type)` to return `allocated_variants`; summing those values per card gives the existing `allocated` and `available` totals. Both also load each card's `card_catalog_variants` and `card_variant_quantities` via separate `selectinload`s rather than a single combined `joinedload` — joining two one-to-many collections in the same query multiplies their row counts together (a cartesian product) before SQLAlchemy de-duplicates them back into objects, which `selectinload`'s batched `IN`-query approach avoids.

`GET /api/cards/search` additionally filters/sorts/paginates in SQL (shared with `GET /api/catalog` via `catalog_search.py` — see `decisions.md`) rather than shipping the whole collection for the frontend to filter, and its response (`CardPage`) carries `total`/`total_quantity` (row count and summed quantity across every card matching the current filters, not just the returned page — via a `count().over()`/`sum(...).over()` window pair riding along with the page query, same trick `GET /api/catalog` uses for `total`) plus `collection_total_quantity` (summed quantity across the whole collection, ignoring filters — a separate cheap indexed aggregate). Availability filtering (`available`/`unavailable`) joins two grouped subqueries (owned quantity per card, allocated quantity per card) onto the main query rather than computing it in Python post-query, so filtering by availability doesn't require pulling every candidate row into memory first. `GET /api/cards/filter-options` returns the distinct sets/types/rarities/owned-variants across the whole collection (unfiltered) that populate the Collection page's filter dropdowns.

---

## Business Rules (enforced at the API layer)

| Rule                          | Check                                                               |
|-------------------------------|---------------------------------------------------------------------|
| Deck max 60 cards             | Before add/update: deck total + new qty ≤ 60. Doesn't apply to `phantom` decks — see "`phantom` decks" under `deck_cards` above |
| Max 4 copies per card per deck| `quantity_in_deck` ≤ 4 for any single card row, except Basic Energy, which is unlimited — matches real Pokémon TCG deck-building rules. There's no dedicated "is basic energy" column; it's identified by name via `is_basic_energy()` (`backend/catalog_refresh/energy_names.py`, used by `_is_basic_energy()` in `routers/decks.py` and mirrored in frontend `isBasicEnergy()` in `deck-visuals.ts`), matching the generic element name (Grass/Fire/Water/Lightning/Psychic/Fighting/Darkness/Metal/Fairy Energy). The defensive matcher also recognizes single-letter (`Basic G Energy`), full-word (`Basic Grass Energy`), and dated (`Basic Grass Energy (2024)`/`Grass Energy (2024)`) forms, so legacy/un-normalized catalog rows remain exempt. Doesn't apply to `phantom` decks |
| No over-allocation            | quantity_in_deck across all decks for a card ≤ that card's total quantity (SUM across `card_variant_quantities`) |
| Variant quantity ≥ 1 while owned | Validated on `card_variant_quantities` creation/update — a variant row dropping to 0 is deleted rather than stored, see `card_variant_quantities` above |
| Quantity can't go below use   | Can't reduce a card's total quantity (summed across variants) below what's already allocated to decks |
| Only catalog-existing variants can be owned | A `card_variant_quantities` row's `variant_type` must exist in that card's `card_catalog_variants` — can't record owning a Master Ball reverse copy of a card that was never printed in that variant |
| One collection row per catalog card, per user | `(user_id, catalog_id)` is unique in `cards` — adding an already-owned card reuses its existing row and increments/creates the relevant `card_variant_quantities` row instead of inserting a duplicate `cards` row |
| Data is siloed per user | Every `cards`/`decks` read/write is scoped to the authenticated user's own `user_id` (404 on any other user's row by id), except the read-only `GET /api/decks/combat-options` used by the Combat Log's deck pickers — see "Multi-user Data Ownership" in `decisions.md` |
| Deck name unique per owner | `(user_id, name)` is unique in `decks`, not `name` alone — two different users can name a deck the same thing |
| Bulk add cards to a deck | Same three deck rules above (60-card total, 4-copy max except Basic Energy, available ≥ requested) apply per card, validated for the whole batch before any row is written; a card already in the deck has its quantity incremented instead of erroring |
| Add to collection + deck in one batch (Browse page) | When a deck is picked alongside the Browse staging list, the collection add (creating/incrementing `cards` rows) and the deck add (creating/incrementing `deck_cards` rows, using the same queued quantity as the collection side) happen in one transaction, validated against the same deck rules above before any row is written — a failure on the deck side rolls back the collection add too |
| Every ownership change is logged | Any insert/update/delete on `card_variant_quantities` (add to collection, quantity edit, delete, import) writes a `collection_history` row in the same transaction |
| Every deck change is logged | Any insert/update/delete affecting a deck (create, rename, description edit, copy, card add/quantity-change/remove) writes a `deck_history` row in the same transaction |
| Deck upgrade drafts are Normal-only | `deck_upgrade_drafts.deck_id` must reference a `deck_type = 'normal'` deck — rejected (400) for `phantom` decks. See `deck_upgrade_drafts`/`deck_upgrade_draft_cards` above |
| Draft entry result stays in range | `quantity_delta` can't push a card's resulting quantity (baseline + delta) below `0` or above `4` (Basic Energy unlimited) — checked when the entry is added/edited, not just at apply time, and also when a deck export's `drafts` are recreated on import |
| Deck import rejects drafts on non-Normal decks | Importing a deck (single or bulk) whose file has a non-empty `drafts` array for a `phantom` deck (or one with no `deck_type`) is rejected — same Normal-only rule as creating a draft directly |
| Applying a draft re-validates and consumes it | Apply runs every entry's add/update/remove against the deck's current state in one all-or-nothing transaction (60-card total, 4-copy cap, availability re-checked live); on success each change is logged to `deck_history` and the draft row is deleted. On failure, nothing is written and the draft is untouched |
| Copy a deck | All-or-nothing: rejected if the target name is already taken, or if any card doesn't have enough available copies (shared across all decks) to duplicate at its original quantity |
| Deck type is set at creation only | `decks.deck_type` (`normal`/`phantom`) cannot be changed after the deck is created. Copying a deck always preserves the source deck's type — there's no way to copy a `phantom` deck into a `normal` one or vice versa |
| Phantom decks aren't allocation-tracked | `deck_cards` rows for a `phantom` deck reference `card_catalog` via `catalog_id`, never `cards` via `card_id` — see "`phantom` decks" above. Deleting an owned card is only blocked by it being allocated (`card_id`-linked) to a `normal` deck; appearing in a phantom deck doesn't block deletion |
| Combat Log deck pickers exclude phantom decks | `GET /api/decks/combat-options` only returns `normal` decks — a phantom deck isn't a real, playable decklist, so it can't be picked to log a combat |
| Combat loser score range | `combats.loser_score` must be `1`–`6` |
| Combat winner is one of the two sides | `combats.winner` must be `a` or `b` |
| Delete a card blocked while allocated | Single-card delete (`DELETE /api/cards/{id}`) fails if the card is in any `deck_cards` row — the user must remove it from all decks first |
| Delete-all cascades the current user's own data | `DELETE /api/cards` (no id) wipes only the authenticated user's own `cards`, `deck_cards`, and `decks` rows (which cascades that user's `deck_history` via `ON DELETE CASCADE`), plus any `combats` row referencing one of that user's just-deleted decks (not DB-cascaded, deleted explicitly first) — this can remove a combat even if the *other* side's deck belongs to a different user, since a combat can't be left dangling. A `collection_history` "removed" row is still written per card before the wipe. Other users' data is untouched. Intended for a full test-data reset of your own account, not day-to-day use |
| Delete-all decks cascades combats, not the collection | `DELETE /api/decks` (no id) wipes only the authenticated user's own `decks` rows (which cascades that user's `deck_cards`/`deck_history` via `ON DELETE CASCADE`) plus any `combats` row referencing one of those decks (deleted explicitly first, same reason as above). Unlike the collection-wide wipe, `cards` rows are untouched — only their deck allocations are freed. Other users' decks are untouched |
| Delete-all combats stays global | `DELETE /api/combats` (no id — wipes every logged combat, across every user) deletes only `combats` rows. Decks, `deck_cards`, and `cards` are untouched — combats are a shared results log only, not linked to deck-building or siloed like `cards`/`decks` are |
| Combat import-all matches decks/players by name/email | `POST /api/combats/import-all` resolves each entry's `deck_a_name`/`deck_b_name` against `decks.name` and `player_a_email`/`player_b_email` against `users.email`, not raw ids (which wouldn't survive a re-import into a different database). Since deck names are only unique per-owner, the export also carries `deck_a_owner_email`/`deck_b_owner_email`, used to disambiguate when present (falling back to name-only matching for older export files or un-backfilled decks). All-or-nothing: any entry naming an unknown deck/player, or with an invalid `winner`/`loser_score`/`played_at`, rejects the whole file |
| Share links are siloed per user | `GET`/`DELETE /api/shares*` (create/list/revoke) only ever read/write the authenticated user's own `set_shares` rows — revoking or listing another user's share 404s, same silo rule as `cards`/`decks` |
| Share duration is a fixed set of choices | `POST /api/shares`'s `duration_days` must be one of `1`/`3`/`7`/`30` — rejected (400) otherwise, rather than accepting an arbitrary integer |
| A public share only ever exposes one set, read-only | `GET /api/public/shares/{token}` (no auth) returns the owner's owned/missing cards for `set_shares.set_code` only — set logo/name/card_count/release_date, per-card owned quantity, and each card's `card_catalog_variants` print types (`print_variants`, so the shared page's "show variants" toggle can render exploded tiles) — nothing else about the owner's account (no email/pseudo, no other sets, no other pages). Expired or revoked tokens 404 the same as an unknown one |
| Shopping list name unique per owner | `(user_id, name)` is unique in `shopping_lists`, not `name` alone — same convention as `decks.name` |
| Shopping list quantity stays in range | `shopping_list_cards.quantity_owned` must stay within `0..quantity_needed` — validated on every update |
| Shopping list paste merges, never lowers | Pasting into an existing list adds the parsed quantity onto `quantity_needed` for a card already in the list (`quantity_owned` untouched) and creates a new row (`quantity_owned = 0`) for a newly-matched card; a line that doesn't match any `card_catalog` row is dropped entirely, not shown |
| Deleting a shopping list cascades its cards | `DELETE /api/shopping-lists/{id}` removes the list's `shopping_list_cards` rows too (`ON DELETE CASCADE`) |

Manual catalog correction: removed the two `finalist_professor_program` (source version 220) catalog variant rows for POR 84 and PRE 109 after their references were removed from saved HTML. There were no ownership quantity or deck-card rows for this type. HTML import upserts variants without deleting absent ones, so this correction was applied directly to the database; the type identifier remains supported for any future source references.

The personal set detail Standard grid uses `card_variant_quantities` for `variant_type=standard` for quantities and completion, matching the main Sets exact Standard selector. Only catalog cards with a Standard print participate. The deck-exclusion toggle subtracts `allocated_variants[variant_type]` from each displayed print quantity (floored at zero), including in the Standard grid badge, multiple-print grid, binder, and checklist views. The missing-card text export uses the same exact-print rule for its selected print. Four Standard copies allocated to a deck do not reduce an owned Reverse copy.

The public shared set Standard view applies the same exact Standard ownership and completion rules using token-scoped `variants` quantities; selected print types restrict `print_variants` before grid/checklist counting. No additional public API fields or database columns are needed.

Set detail Missing only filtering (personal and public) checks each selected print independently using its variant quantity. Owned prints are removed from displayed tiles and checklist cells; a card remains only if at least one selected print is missing. The personal Standard grid uses its existing deck-excluded Standard quantity when that toggle is enabled.
