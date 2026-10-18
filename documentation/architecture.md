# Architecture

## Overview

The frontend uses Node 22 (at least 22.22.3) in both Docker build stages and
development. Both images install the committed dependency lockfile with `npm ci`.
After changing frontend dependencies, rebuild and recreate the frontend with
`docker compose up -d --build --force-recreate --renew-anon-volumes --no-deps frontend`
so its anonymous `node_modules` volume and running Angular CLI use the new versions.
`frontend/.dockerignore` excludes host `node_modules`, Angular cache, and build
output from the image context so they cannot overwrite the image's `npm ci` install.
Unit tests run with `docker compose exec -T frontend
npm test -- --watch=false` using Angular's Vitest runner and jsdom; no browser
installation is required. Check dev compilation with `docker compose logs frontend`.

Docker Compose can reuse the frontend's anonymous `node_modules` volume when
recreating the container, even after rebuilding its image. If logs report that
`ChangeDetectionStrategy.Eager` does not exist or that `currentLang()` is not
callable, check the installed Angular/ngx-translate versions inside the container:
these errors indicate dependencies from before the Angular 22 migration. Run the
recreate command above, then confirm a
successful rebuild in the frontend logs before loading `http://localhost:4200`.

On this WSL development machine, use Docker Desktop. A separately running native
WSL Docker daemon can keep ports 4200/8000/5432 bound to its own containers even
while the Docker CLI targets Docker Desktop. If the Desktop frontend compiles and
responds inside its container but localhost resets connections, check for native
`docker-proxy` processes and stop the conflicting native services with
`sudo systemctl stop docker.service docker.socket`. This requires the local sudo
password and stops containers managed by the native daemon; Desktop containers
remain running. Do not run both runtimes for this project.

A personal Pokemon card collection and deck-building app. Originally local-only, now also deployed to `cards.alanbignon.com` on a VPS, behind a login (see "Authentication" below). The database, backend, and frontend are all orchestrated with Docker Compose, in dev and in production.

Backend tests use the default `pokemon_cards_test` database with a fresh, disposable PostgreSQL schema per pytest run, built from current models and removed at session teardown. `uv run pytest` in `backend/` (or `make test`) needs only the running Postgres service; `TEST_DATABASE_URL` is an optional override, not a required setup step. This keeps tests independent of stale public test tables and isolates concurrent runs.

## Folder Structure

```
pokemon_cards/
├── docker-compose.yml         # Orchestrates the db + backend + frontend (dev) services; mounts ./DATA read-only at /catalog-source (outside the /app bind mount)
├── DATA/                      # Hand-saved pokecardex.com HTML per set, the sole input to the catalog import (see "Card Catalog & Images" below)
│   └── <series>/              # optional name.txt: `fr,en` localized series labels
│       └── <set_code>/        # e.g. "Scarlet & Violet"/SVI/ -- {code}_en.html, {code}_fr.html, {code}_en_header.html, {code}_fr_header.html, {code}_rarity.txt
├── backend/
│   ├── Dockerfile             # Builds the FastAPI service image (uses uv)
│   ├── .dockerignore          # Excludes data/ so scraped images/metadata are never baked into the image
│   ├── app.py                 # FastAPI app entry point, router registration, static image mount, CORS
│   ├── core/                  # Cross-cutting infrastructure
│   │   ├── auth.py            # Trusted-edge authentication dependencies
│   │   ├── config.py          # Environment-backed app/database/auth settings
│   │   └── database.py        # PostgreSQL engine, session management, Base
│   ├── domains/               # Business capabilities; each router keeps its API prefix
│   │   ├── catalog/
│   │   │   ├── router.py      # Catalog browse, refresh, import/export endpoints
│   │   │   ├── search.py      # Shared catalog/collection search and ordering logic
│   │   │   └── refresh/       # DATA/ HTML import, assets, thumbnails, CLIP pipeline
│   │   ├── collection/router.py # Owned-card CRUD and collection import/export
│   │   ├── decks/             # Deck CRUD, upgrades, exports, and conversion
│   │   ├── gameplay/router.py # Combat log endpoints
│   │   ├── scanning/router.py # Card scan identification endpoint
│   │   ├── sharing/router.py  # Authenticated share CRUD + public token-scoped set/image endpoints
│   │   ├── shopping/          # Shopping lists and purchase tracking
│   │   ├── users/router.py    # Local shadow-user listing
│   │   └── shared/            # ORM models, Pydantic API schemas, card variants, display helpers
│   ├── alembic.ini             # Alembic config (DB URL overridden at runtime from DATABASE_URL, see env.py)
│   ├── alembic/
│   │   ├── env.py             # Points target_metadata at Base.metadata; reads DATABASE_URL
│   │   └── versions/          # Migration scripts, one per schema change (see decisions.md "Schema Migrations")
│   ├── data/                  # Every downloaded asset -- the only scraped data still on the host disk, not baked into the built image
│   │   │                      # (see Card Catalog & Images below). Nested per set, mirroring DATA/'s own layout:
│   │   └── <series>/<set_code>/
│   │       ├── {code}_logo_EN.png / _logo_FR.png / _symbol.png
│   │       ├── cards/         # Full-res scans, "{number}_{name-slug}_{variant}_{EN|FR}.jpg"
│   │       └── thumbnails/    # 300px JPEG thumbnails, same filenames as cards/ (see decisions.md "Card Thumbnails")
│   ├── scripts/
│   │   ├── backfill_embeddings.py         # One-off: computes CLIP image_embedding(_fr) for any card_catalog row still missing one (see decisions.md "Card Scan Recognition")
│   │   └── import_legacy_collection.py    # One-off: imports an old-format collection export (from before this rewrite) into the rebuilt catalog for one user, translating historical set-code aliases/WDC/gallery scan slots and retired Sword & Shield Energy pseudo-sets (to their dated print in the dedicated Energies set) before matching; unresolved cards are skipped, not errored
│   │   └── convert_legacy_decks.py         # One-off: converts an old-format deck bundle to the current set-code/card-number import format using legacy identity rules; unresolved entries stop conversion without writing output
├── frontend/                 # Angular project (created with `ng new`)
│   ├── .dockerignore          # Excludes host dependencies and generated build files from Docker images
│   ├── Dockerfile.dev         # Dev image: `ng serve` on 0.0.0.0, bind-mounted for live reload
│   ├── Dockerfile             # Prod image: multi-stage `ng build` → nginx serving the static output
│   ├── nginx.conf             # Prod nginx: serves the Angular build, proxies /api/ and /card-images/ to backend (plain HTTP — TLS terminated upstream by the shared edge proxy, see decisions.md)
│   ├── src/
│   │   ├── environments/
│   │   │   ├── environment.ts             # prod: relative /api + /card-images (same origin)
│   │   │   └── environment.development.ts # dev: http://localhost:8000
│   │   └── app/
│   │       ├── models/
│   │       │   ├── card.model.ts
│   │       │   └── deck.model.ts
│   │       ├── services/
│   │       │   ├── catalog.service.ts   # HttpClient calls for /api/catalog (browse, search, refresh)
│   │       │   ├── cards.service.ts     # HttpClient calls for /api/cards
│   │       │   ├── decks.service.ts     # HttpClient calls for /api/decks (incl. bulk add)
│   │       │   ├── deck-list.service.ts # Client-side staging list for "add to deck", persisted to localStorage
│   │       │   ├── convert.service.ts   # HttpClient call for POST /api/convert/decklist
│   │       │   ├── scan.service.ts      # HttpClient call for POST /api/scan/identify (see "Card Scan Recognition" below)
│   │       │   └── shopping-list.service.ts # HttpClient calls for /api/shopping-lists
│   │       ├── auth/                  # Talks to the separate auth-service project, not this app's own backend — see decisions.md's "Authentication"
│   │       │   ├── auth.service.ts        # loggedIn signal; checkSession() calls auth-service's /api/auth/me cross-origin (no local logout — see features.md's "Authentication")
│   │       │   ├── auth.interceptor.ts    # withCredentials, attaches CSRF header, retries once via auth-service's /api/auth/refresh on 401
│   │       │   └── auth.guard.ts          # Route guard redirecting to https://auth.alanbignon.com/login when logged out
│   │       └── components/
│   │           ├── sets/               # Series/Sets browsing (see features.md "Sets")
│   │           │   ├── sets-list/      # Grid of sets grouped by series, newest first, with search
│   │           │   ├── set-card-grid/  # Shared standard/grouped variant grid, checklist, and styling; page adapters supply images/ownership, optional template supplies quantity controls
│   │           │   ├── set-filters/    # Shared personal/public rarity and multi-select print controls, icons, and styling; page handlers supply selections
│   │           │   ├── set-detail/     # One set's full card list, dimmed for cards not owned
│   │           │   └── shared-set/     # Public, unauthenticated read-only view at /shared/:token (see features.md "Share a set") — excluded from auth.guard
│   │           ├── missing-intervals/  # Compact stable set grid, fixed bottom ranges, and per-reverse-type filters
│   │           ├── browse/            # Browse/search the full card catalog, add to collection
│   │           ├── collection/        # Collection list + edit/remove owned card, queue cards for a deck
│   │           ├── deck-list-panel/   # Right-side panel: review/submit the staging list to a deck
│   │           ├── deck-list/         # All decks overview
│   │           ├── deck-detail/       # Single deck view + card builder
│   │           ├── convert/           # Convertisseur page: paste a decklist, view/copy it converted, matched cards with images
│   │           ├── scan/              # Scan page: live camera view + frame-aspect-aware fixed guide box, button-triggered match (POST /api/scan/identify) (see features.md "Card Scan")
│   │           ├── shopping-lists/    # Shopping page: named, saved checklists tracking a manual "secured so far" tally against a pasted decklist (see features.md "Shopping Lists")
│   │           │   ├── shopping-list-list/   # List of your shopping lists, with progress summaries; create/rename/delete
│   │           │   └── shopping-list-detail/ # One list's cards: search/filter/sort, quantity_owned steppers, paste-more
│   │           ├── gestion/           # Gestion page: centralizes the admin/bulk actions for Collection/Decks/Combats/Purchases (see features.md "Gestion"), plus a button to Design
│   │           ├── catalog-management/ # Catalog Management page: admin-only, per-step refresh/import/export/stats for the catalog (see features.md "Catalog Management")
│   │           └── design/            # Design system reference page, reached via a button on Gestion rather than its own nav link
│   ├── angular.json
│   └── package.json
├── docker-compose.prod.yml    # Prod stack: db + backend + nginx-frontend, joins the shared edge proxy's external network, no ports published to the host
├── .github/workflows/deploy.yml  # On push to main: SSH to the VPS, `docker compose -f docker-compose.prod.yml up --build -d`
└── documentation/
    ├── architecture.md       # This file
    ├── data-model.md
    ├── decisions.md
    ├── features.md
    └── ideas.md
```

## Request Flow

```
Angular (dev container, port 4200)     Angular (dist/frontend/browser, built)
    │                                       │
    │  HTTP (HttpClient / REST)             │  served as static files
    │  CORS allowed in dev                  │
    ▼                                       ▼
FastAPI (uvicorn, port 8000, in Docker)  ──┘
    │
    │  SQLAlchemy ORM
    ▼
PostgreSQL (db service, in Docker)
```

## Environments

**Development:**
- `docker compose up` starts all three services on the Compose network: `db` (PostgreSQL), `backend` (FastAPI/uvicorn), and `frontend` (Angular's `ng serve`, via `frontend/Dockerfile.dev`).
- `backend` connects to Postgres via the `db` service name, not `localhost`.
- The `frontend` container bind-mounts `./frontend:/app` (with an anonymous volume over `node_modules`) so edits on the host live-reload in the container; it runs `ng serve --host 0.0.0.0 --poll 2000` (polling because file-change events don't reliably cross the bind mount) and publishes port 4200 to the host.
- The frontend still calls the backend at `http://localhost:8000` from the browser (not the Compose service name) since `HttpClient` runs client-side in the host browser, outside the Compose network.
- FastAPI has CORS configured to allow `http://localhost:4200`.
- `backend`'s `REQUIRE_AUTH` is set to `"false"` (see `.env.template` and `decisions.md`'s "Authentication") so login isn't required locally — there's no `auth-service` running in dev, and prod's `POSTGRES_PASSWORD` comes from a project-root `.env` file (see `.env.template`), loaded automatically by `docker compose` for both `docker-compose.yml` and `docker-compose.prod.yml`.

**Production:** deployed to a VPS at `cards.alanbignon.com`, alongside the sibling `workout` project and the shared `auth-service` project (see decisions.md's "Production Deployment" and "Authentication" entries for the reasoning).

```
Internet
   │
   ▼
[shared edge proxy]  nginx + certbot, the only thing binding host 80/443
   │  routes by Host header, lives outside all three app repos
   ├── alanbignon.com*        → workout stack
   ├── auth.alanbignon.com    → auth-service stack (shared login, see decisions.md)
   └── cards.alanbignon.com   → pokemon_cards stack:
         │  (first: auth_request subrequest to auth-service's /internal/validate —
         │   gates /api/ AND /card-images/)
         ▼
      [nginx] (frontend container, plain HTTP, unpublished — joins the edge's
               external network) — serves the built Angular app, proxies
               /api/ and /card-images/ to backend
         │
         ▼
      [backend] (FastAPI/uvicorn) ──SQLAlchemy──▶ [db] (Postgres)
```

- `docker-compose.prod.yml` (project root) defines `db`, `backend`, and `frontend` (nginx) — none publish ports to the host; only `frontend` joins the shared edge proxy's external Docker network, so the edge proxy can reach it by service name. Like the dev compose file, its backend mounts the checked-out project-root `DATA/` folder read-only at `/catalog-source`, outside `/app`, so Docker does not create a `backend/DATA` nested mount-point and the production HTML-import job receives the same input files.
- `frontend`'s prod Dockerfile multi-stage builds: `ng build` → copies `dist/frontend/browser/` into an nginx image. `frontend/nginx.conf` serves that output at `/`, proxies `/api/` and `/card-images/` to `backend:8000`, and falls through everything else to `index.html` for Angular routing. The `/card-images/` `location` block needs the `^~` modifier — without it, nginx's location-matching order lets a *regex* location win over a plain-prefix one regardless of specificity, and `nginx.conf`'s trailing `location ~* \.(js|css|png|ico|woff2?)$` cache-headers block would otherwise intercept the `.png` logo/symbol files now served under `/card-images/` too (see decisions.md's "Set Logos" for the historical incident this bit us with under the old per-category mounts).
- The whole app requires login (see "Authentication" in `decisions.md` and `features.md`) — there is no anonymous/public route once deployed.
- Deploy is CI-driven: `.github/workflows/deploy.yml` SSHes into the VPS on every push to `main` and runs `docker compose -f docker-compose.prod.yml up --build -d`. The backend container runs `alembic upgrade head` before starting `uvicorn` (see decisions.md "Schema Migrations"), so schema changes committed alongside a model change are applied automatically on every deploy.
- The card catalog data is seeded post-deploy by running `POST /api/catalog/refresh` (or its HTML-import step) against the deployed checkout's read-only `DATA/` mount, or via `POST /api/catalog/import/images` (upload a `backend/data/` zip produced by `GET /api/catalog/export/images` locally) through the Catalog Management page, rather than copied over SSH.

## Card Catalog & Images

The single-set missing-card text export (`GET /api/catalog/sets/{set_code}/missing/text`) accepts an optional `variant_type`. When specified, catalog availability, owned quantities, and deck allocations are checked for that exact print; omitting it preserves aggregate ownership behavior. Unknown variant types return 422.

`backend/tests/catalog/test_missing_export.py` verifies exact-print ownership filtering, unavailable prints, default aggregate behavior, and invalid variant rejection.

- The card catalog is imported from the project-root `DATA/` folder — hand-saved pokecardex.com HTML, `DATA/<series>/<set_code>/{code}_en.html`, `{code}_fr.html`, `{code}_en_header.html`, `{code}_fr_header.html`, `{code}_rarity.txt` per set — straight into the `card_catalog` Postgres table (see `data-model.md`). `series` is literally the top-level `DATA/` folder name (e.g. "Mega Evolution", "Scarlet & Violet", "World Championships") — there's no separate live scrape of any third-party catalog site any more, and no derived "category" grouping either (see `decisions.md`'s "DATA/-driven catalog import"). The dedicated `DATA/Energies/Energies/` grid is parsed by HTML position because it has no alt-text IDs and its scan-CDN numbers do not follow the grid order; other ordinary sets use the CDN number. The DB is the sole source of truth for catalog metadata; the only data still living on disk is `backend/data/`.
- Sword & Shield's tracked set folders — `ASR`, `BRS`, `CEL`, `CRE`, `CRZ`, `EVS`, `FST`, `LOR`, `PGO`, `PRSWSH`, `SIT`, `SWSH1`-`SWSH5`, `SWSH35`, and `SWSH45` — contain hand-saved HTML input plus `id,rarity,supertype` rarity files whose ID rows are the final numeric segments of the English standard-scan URLs, in grid order. Rarity and supertype values are populated from the project-root `metadata.json` snapshot.
- Both Compose configurations mount the project-root `DATA/` folder read-only at `/catalog-source`, configured through `CATALOG_DATA_ROOT`; the code defaults to relative `DATA/` when that variable is absent, so project-root scripts and tests still work. Keeping the mount outside the `/app` backend bind mount prevents Docker from creating an empty `backend/DATA` directory. `backend/data/` is the separate, writable folder every downloaded asset lands in (a direct dev bind mount locally and the `backend_data` named volume in production, excluded from the built image by `.dockerignore`).
- FastAPI mounts the whole `backend/data/` tree as one static route, `/card-images/...`, via `StaticFiles` — every path the API hands back (`card_catalog.image_path`/`image_path_fr`, `card_catalog_variants`' paths, `GET /api/catalog/sets`' `logo_path`/`logo_path_fr`/`symbol_path`) is already relative to this one root, so a single mount serves scans, thumbnails, and set logos/symbols alike (replacing the old per-category `/card-thumbnails`, `/set-logos`, `/set-symbols`, `/set-logos-fr`, `/set-symbols-fr`, `/variant-images` mounts). The one path that does *not* go through this mount is a public share page's images, served token-scoped from `/api/public/shares/{token}/images/...` off the same `backend/data/` root — see `decisions.md`'s "Set Sharing". `frontend/nginx.conf`'s prod proxy `location` block is likewise consolidated down to just `/card-images/`. A thumbnail has no mount of its own either — `CatalogService.thumbnailUrl()` derives it by string-replacing `/cards/` → `/thumbnails/` in the card's own `image_path` before building the `/card-images/`-relative URL, since a card's thumbnail always sits in a sibling `thumbnails/` folder next to its `cards/` folder.
- **Card thumbnails:** every standard full-res card scan has a 300px-wide JPEG thumbnail in its set's sibling `thumbnails/` folder (same filename, see `decisions.md`'s "Card Thumbnails" for the full rationale). `domains/catalog/refresh/thumbnails.py` generates missing thumbnails as an independent job, rather than inline with scan downloading. During a full refresh it consumes scans as `image_scraper.py::scrape_images()` writes them, concurrently, then makes a final catch-up pass. A thumbnail failure therefore cannot stop downloading. The Angular frontend uses `CatalogService.thumbnailUrl()` for grid tiles/table rows/hand-fan cards across Browse, Collection, Deck List, Deck Detail, and the Decklist Converter, reserving the full-res `imageUrl()` for the shared card-detail modal.
- **Catalog refresh:** a 7-step pipeline (`backend/domains/catalog/router.py`'s `REFRESH_STEPS` registry) — `import_html` (parse `DATA/` into `card_catalog` rows *and* `card_catalog_variants` rows for every variant the grid HTML shows — standard, reverse, ball-pattern — no network calls, see `domains/catalog/refresh/html_import.py`), then concurrent `scrape_images` (download every still-missing scan, standard and variant alike, from the URLs `import_html` captured) and `generate_thumbnails` (create missing thumbnails from standard scans), followed by `scrape_logos_symbols` (download each set's logo/symbol straight from its header HTML's URLs) then `download_variant_icons` (cache original print badges from saved HTML), and `update_embeddings` last (CLIP, sees every image the earlier steps landed). Each is triggerable on its own from the Catalog Management page via `POST /api/catalog/refresh/steps/{step_key}` (polled at `GET /api/catalog/refresh/steps/{step_key}/status`), plus a "run all" combo at `POST /api/catalog/refresh` (polled at `GET /api/catalog/refresh/status`). During a full refresh, image-download attempts and embedding batches publish their completed/total counts to both their own step state and the combo state, so the full-refresh UI shows live progress for those long-running phases. Progress is tracked by `domains/catalog/refresh/step_progress.py` — one `StepState` per step key (`"__all__"` for the combo), in-memory, no DB table. The full-refresh combo is exclusive, while compatible standalone steps may overlap.
- **Image-download execution:** `scrape_images` keeps at most 8 known scan-CDN requests in flight and applies a 0.1-second post-request delay per worker. Responses are written as they complete, preventing one slow URL from serializing the catalog or retaining a full run in memory. Backend logs record the start and final result for each set, plus every 100 completed cards within a set. The standalone image-download, thumbnail-generation, embedding-backfill, and logo-download jobs are compatible: an image download may begin while thumbnail or CLIP work is active. `import_html` and the full-refresh combo stay exclusive because they alter catalog structure and pipeline ordering.
- **Catalog image import/export:** `POST`/`GET /api/catalog/import/images` / `export/images` accept `french`, `english`, `standard`, `variants`, `logos`, and `symbols` boolean filters plus a repeated optional `set_code` filter (all asset booleans default to true and omitting `set_code` means every set, preserving full-archive compatibility). Standard covers standard scans plus their thumbnails; Variants covers non-standard scans; Logos and Symbols independently cover set assets. Import applies the same filters as export, copies matching files without overwriting existing ones, then deterministically reconnects any pending/missing standard and variant image-path columns to restored scan filenames before rebuilding CLIP embeddings. This makes image restoration work with a freshly HTML-imported catalog without re-downloading scans. Both actions run synchronously. During the image import request, the UI polls admin-only `GET /api/catalog/import/images/status` every 500 ms for process-local `import_images` state (reset on backend restart), using the existing thread-safe step progress store. Import holds the exclusive catalog job lock and reports four equally weighted phases: extraction per ZIP entry, copying per selected file (including skipped existing files), linking per catalog card, and missing CLIP embedding computation per batch before index reload. Status reaches 100% only on successful completion; errors release the lock and mark the status failed. Upload progress is shown separately before processing starts.
- **Import/Export embeddings:** a pair of in-app actions for the CLIP embeddings the Card Scan feature matches against (`card_catalog.image_embedding`/`image_embedding_fr` -- see "Card Scan Recognition" below). `GET /api/catalog/export/embeddings` reads every row with a computed embedding straight from Postgres and writes a `card_embeddings.npz` -- two independent `(image_path, embedding matrix)` pairs, one per language. `POST /api/catalog/import/embeddings` reads the `.npz` back, resolves every `image_path` to a `card_catalog.id` in one query, then writes both languages via `Session.bulk_update_mappings` and calls `clip_embed.reload(db)`. Both endpoints are synchronous — a bulk DB write with no image decoding or model inference is fast even at full-catalog size.
- **Collection import:** on the Collection page, `POST /api/cards/import` accepts a `.json` export (see `features.md`) and runs synchronously in the request. All-or-nothing: every entry is checked (well-formed, `image_path` matches a catalog card) before any row is written. For an export produced *before* this rewrite, whose `image_path`s no longer resolve against the new `backend/data/` layout, use `backend/scripts/import_legacy_collection.py` instead. It translates historical set-code aliases, World Championships/Trainer/Galarian Gallery scan-slot identifiers, and retired Sword & Shield Energy pseudo-sets to their matching 2020/2022 prints in `Energies`; native SVE and MEE Energy rows retain their own set and card number. Only individually unresolved cards are skipped and reported.
- **Bulk deck export/import:** `GET /api/decks/export` and `POST /api/decks/import-all` bundle every deck into/from a single `decks.json` (an array of the same per-deck shape, including `deck_type`, that `GET /api/decks/{id}/export` / `POST /api/decks/import` already use — see `features.md`). Each card and draft entry is identified by `set_code` and `card_number`, not a catalog image path. Unlike the collection/catalog imports, this runs synchronously in the request (decks are small, no background job/polling needed). It's all-or-nothing across the whole file, but unlike the single-deck import (which validates everything up front before writing anything), it creates and flushes (not commits) each deck in turn, reusing the same per-card checks as the single-deck import for every deck — flushing as it goes is what lets a later deck's availability check correctly see cards already claimed by an earlier deck in the same batch, since `_allocated_for` just queries the `deck_cards` table. If any deck fails validation, the whole transaction is rolled back before the error is raised, so nothing from the batch is left behind. The legacy deck converter remains available for old set-code/card-number aliases; it writes nothing unless every card and draft entry resolves. Registered before `GET /{deck_id}` in `backend/domains/decks/router.py` so the literal `/export` path isn't shadowed by the `{deck_id}` path parameter.
- **Bulk combat export/import/delete:** `GET /api/combats/export`, `POST /api/combats/import-all`, and `DELETE /api/combats` back the Gestion page's Combats section (`features.md`'s "Export/Import/Delete all combats"). Unlike deck/collection card exports (which identify cards by catalog fields), a combat's export entry references each side's deck by name and player by email/pseudo, since `deck_id`/`player_id` are meaningless across a re-import into a different database. Import is all-or-nothing and synchronous: every entry's deck names and player emails are resolved against the current database and fully validated (winner, loser_score, played_at) before any row is written; a `models.Combat` is only added to the session once every entry in the file has passed, so one bad entry rejects the whole batch. Registered before `PUT/DELETE /{combat_id}` in `backend/domains/gameplay/router.py` so `/export`/`/import-all` aren't shadowed by the `{combat_id}` path parameter.
- **Catalog export:** an in-app action (also in the Browse view) hits `GET /api/catalog/export`, which reads every `card_catalog` row (plus its `card_catalog_variants`) and returns them as a single `cards_metadata.json`-shaped JSON download. Since Postgres is the sole source of truth for catalog metadata, this is the only way to get a snapshot of it without re-running the DATA/-import refresh.
- **Catalog metadata import:** admin-only `POST /api/catalog/import/metadata` accepts multipart field `archive` and synchronously merges the export in one transaction. Uses the exclusive `import_metadata` refresh lock, preserves IDs, merges variants by type, and reloads the CLIP index after commit. No background polling or filesystem writes; supersedes the historical background metadata workflow in decisions.md.
- **Decklist conversion:** the Convertisseur page's `POST /api/convert/decklist` (`backend/domains/decks/convert_router.py`, parsing/matching logic in `backend/domains/decks/conversion.py`) takes pasted decklist text, auto-detects whether it's TCGplayer/PTCGL or Cardmarket format, parses every line, and matches each against `card_catalog` (TCGplayer format by `set_code`+`card_number`; Cardmarket format by `name` plus exact case-insensitive `set_code`, with legacy fuzzy `set_name` support). Runs synchronously in the request — parsing/matching a decklist-sized paste (tens of lines) against indexed `card_catalog` columns is fast enough not to need a background job. Read-only: it never writes to `card_catalog`, `cards`, or `decks` — see `features.md`'s "Decklist Converter".

## Card Scan Recognition

- The Scan page (`frontend/src/app/components/scan/`, see `features.md` "Card Scan") opens the device camera via `getUserMedia` and shows a live preview with a fixed guide box drawn over its center — no per-frame detection of any kind. The user aligns the physical card to that box themselves.
- `scan.component.ts` reads the camera stream's own `videoWidth`/`videoHeight` once (on load, not per-frame) and computes the guide box in that same pixel space (`computeGuideBox()`: the largest `CARD_ASPECT_RATIO`-shaped rectangle, centered, that fits within `MAX_BOX_FRACTION` of *both* the frame's width and height — sizing from width first, falling back to height if that would overflow, since a landscape webcam and a portrait phone need very differently shaped/sized boxes to both fit). The box's on-screen CSS position (`guideBoxStyle`, bound on `.guide-box`) and its raw-pixel coordinates (`guideBoxPixels`) are derived from the same numbers, so what's drawn always matches what gets cropped.
- Above the camera preview, a scan-mode toggle lets the user pick **EN** or **FR** before scanning — which language's embedding index the match is run against (see `decisions.md`'s "Card Scan Recognition"); it's a plain component field (`scanLanguage`), not persisted anywhere, defaulting to the account's language preference the same way the rest of the UI does.
- The "Scan card" button captures one frame (`captureFrame()`, a canvas snapshot of the `<video>` element) and posts it, along with the current `guideBoxPixels` (as `left`/`top`/`right`/`bottom` form fields) and `scanLanguage` (as a `language` field, `"en"`/`"fr"`), to `POST /api/scan/identify` — the only endpoint left in `routers/scan.py`. The backend crops to exactly that rectangle (`_clamped_crop_box()`, clamped to the frame's own bounds; falls back to a centered default only if the fields are missing) and embeds the crop via `domains/catalog/refresh/clip_embed.py`'s CLIP model, no detection step in between. See `decisions.md`'s "Card Scan Recognition" for why two earlier detection-based approaches (OCR word-boxes, then OpenCV contour detection) were dropped in favor of a user-aligned guide box, and why the crop box is computed by the frontend and sent per-request rather than a fixed constant shared by hand between frontend and backend.
- `POST /api/scan/identify` matches the crop against the catalog via `domains/catalog/refresh/clip_embed.py`'s CLIP embedding: the crop's embedding is compared (cosine similarity, a vectorized dot product) against the in-memory `numpy` matrix for whichever language the request specified — `card_catalog.image_embedding` for `"en"`, `image_embedding_fr` for `"fr"` (two separate matrices, loaded at startup and rebuilt after any refresh/import, mirroring `translations.py::reload()`'s pattern — see `data-model.md`) — and the closest embedding above a fixed similarity threshold is returned as the match. WC/reprint-set cards have no embedding at all (see `data-model.md`'s `card_catalog.series`), so they're never a match candidate; scanning one resolves to the original card it reprints, if anything.
- The response reports either a matched `card_catalog` row plus the current user's owned quantity broken out per print variant (`schemas.ScanVariantQuantity[]`, one entry per `card_variant_quantities` row with `quantity > 0` — matching resolves to the catalog card only, never a specific variant, so there's no single owned print to report a single quantity for) or "no match" — it never writes to `cards`; adding a newly-identified card still goes through the existing Browse/Collection add flow (see `decisions.md`'s "Card Scan Recognition").
- `image_embedding`/`image_embedding_fr` are computed by `domains/catalog/refresh/clip_embed.py::reload(db, data_dir=None)`, not inline in `scraper.py::download_image()` — unlike thumbnails, an embedding needs a DB write, and the scraper class never touches the database (only `domains/catalog/router.py`'s background jobs do). When `data_dir` is given, `reload()` first backfills whichever of the two embeddings is still missing (skipping any row with `series = 'World Championships'` entirely) but whose corresponding image (`image_path`/`image_path_fr`) already exists on disk; either way it then rebuilds the in-memory matrices from every row that now has at least one.
  - **With backfill** (`data_dir` passed): the dedicated `update_embeddings` refresh step (last in `REFRESH_STEPS`, after every other step that can add images/rows — see "Card Catalog & Images" below), the image import and metadata import background jobs (`domains/catalog/router.py`), and `backend/scripts/backfill_embeddings.py` (a one-off script for catching up rows that predate this feature).
  - **List-only, no backfill** (backend startup, `app.py`): the startup block executes at module-import time, not inside an `@app.on_event("startup")` handler, so it re-runs on every dev `--reload` triggered by a file save — a full backfill pass (a file-existence check, and possibly a CLIP forward pass, per `card_catalog` row) is too heavy to repeat that often. Startup only rebuilds the in-memory matrices from whatever's already embedded; a genuinely fresh checkout needs one `update_embeddings` refresh step (or the one-off script) before Scan has anything to match against.
- The Scan page shows a "couldn't identify" hint for ~1.5s when a button-press identify comes back with no match, and auto-clears a successful match's result banner after the same ~1.5s to resume the guide box — both are pure frontend timers, no backend state.

## Authentication

- The app requires login — see `decisions.md`'s "Authentication" entry for why it now lives in a separate `auth-service` project, and `features.md` for the user-facing flow.
- This app's backend has no login/JWT code of its own: `vps-edge`'s `auth_request` directive calls `auth-service`'s `GET /internal/validate` before proxying any `/api/` request here, and only forwards a trusted `X-User-Id`/`X-User-Email`/`X-User-Pseudo`/`X-User-Language` header quartet. `backend/core/auth.py::require_auth` just checks the `X-User-Id` header is present (skipped entirely in dev via `REQUIRE_AUTH=false`, since dev has no `vps-edge` in front of it).
- The `/card-images/` `StaticFiles` mount (see "Card Catalog & Images" below) has **no** `require_auth` check at the app level — FastAPI's `app.mount()` doesn't accept a `Depends()`. In production, the same `vps-edge`/`auth_request` gate that protects `/api/` also covers this path, in its own `location` block in `vps-edge/nginx.conf`; that edge-level check is the only thing standing between an unauthenticated request and a card image. Dev has no `vps-edge` in front of it, so this mount is unauthenticated there, same as `/api/`.
- Angular's `auth.interceptor.ts` still attaches credentials + the CSRF header (shared `.alanbignon.com` cookies set by `auth-service`) and retries once via a cross-origin call to `auth-service`'s `/api/auth/refresh` on a 401; `auth.guard.ts` calls `auth-service`'s `/api/auth/me` and redirects the browser to `https://auth.alanbignon.com/login?redirect=...` when logged out. Both are no-ops in dev (`environment.development.ts`'s `requireAuth: false`).
- **One deliberate public exception:** `GET /api/public/shares/{token}` and its sibling image routes (see `features.md`'s "Share a set") are the only unauthenticated backend routes, and `/shared/:token` (`components/sets/shared-set/`) is the only frontend route not wrapped in `auth.guard`. In prod this needs `vps-edge/nginx.conf` (a separate repo) to carve out a `location /api/public/` block that skips its `auth_request` gate — this is a deploy dependency outside this repo, not something `docker compose up`/CI here can complete alone. The already-gated `/card-images/` mount needs **no** change: the shared page's card art is served through the token-scoped `/api/public/shares/{token}/...` routes above instead of that mount directly, so it rides the same `/api/public/` carve-out — see `decisions.md`'s "Set Sharing" for why that's deliberate (opening the mount directly would make the entire catalog's images permanently public, not just the images belonging to an active share).
- No `users`/`revoked_tokens` tables in this app's own Postgres anymore (see `data-model.md`) — those live in `auth-service`'s own database.

## Key Constraints

- No live scraping of any third-party site any more — the catalog is imported from local `DATA/` HTML, and the only remaining third-party network calls are downloading card scans/set logos/symbols from pokecardex.com's static CDN (`pokecardex-scans.b-cdn.net`, `pokecardex.b-cdn.net`), whose URLs come straight out of that same HTML. No cloud accounts, no third-party auth provider. One exception: the CLIP model weights (`open_clip`'s `ViT-B-32-quickgelu`, OpenAI-pretrained) are downloaded once from Hugging Face's CDN the first time `domains/catalog/refresh/clip_model.py::load_model()` runs in a given container/environment, then cached locally (`~/.cache/huggingface`) — a one-time dependency fetch, not a per-scan or per-request call, same category as `uv sync` pulling packages rather than the app calling out to a third-party service at runtime.
- Login is required in production (see "Authentication" above); there's no anonymous/public access once deployed.
- Postgres data lives in the `pgdata` Docker volume. Downloaded assets live separately in `backend/data/`: in development, the backend bind mount makes this an ordinary host folder; in production, `backend_data` is a named Docker volume mounted at `/app/data`. Both volumes survive container/image rebuilds but are removed by their environment's `docker compose down -v`. A fresh/empty asset store is repopulated by running `POST /api/catalog/refresh` against the `DATA/` folder, or via `POST /api/catalog/import/images` with an archive produced by `GET /api/catalog/export/images`.
- Angular uses `HttpClient` — all API base URL configuration lives in `environment.ts` so switching between dev and prod is a single variable. The same base URL is used to build card image URLs.
- **Logging:** the backend uses Python's standard `logging` module, configured once at startup (`logging.basicConfig` in `app.py`, INFO level, timestamped format) rather than per-module, so every router/service that does `logging.getLogger(__name__)` logs consistently to stdout (captured by Docker in prod). No log files, no external log aggregation — a personal, single-instance app doesn't need it. The catalog refresh job (see "Card Catalog & Images" above) is the most heavily logged flow: step transitions, per-set/per-batch counts, and any failure are all logged, so progress and errors are traceable in server logs even without the UI open.

The complete saved-HTML print inventory is documented in `documentation/variant-audit.md`. `domains/catalog/refresh/html_import.py` maps every observed versioned scan ID to a print type; `domains/shared/variant_order.py` orders those types, mirrored by `frontend/src/app/models/card.model.ts`. Every supported type uses its original Pokécardex badge cached under `backend/data/variant-icons/` (Standard/Reverse SVGs; all other types PNGs). `domains/catalog/refresh/variant_icons.py` downloads missing files only for exact image URLs present in current saved HTML; removed or unreferenced types are skipped. The `download_variant_icons` step runs after set logos/symbols and before embeddings in full refreshes, and can run independently. `GET /api/public/variant-icons/{filename}` serves only known badges so public shared sets can use the same artwork; scans and other catalog assets keep their existing access rules. Existing refresh, scan downloading, variant ownership, and deck flows consume these normalized types without additional tables.

Variant badge availability: saved HTML references are not a guarantee of CDN availability (the former `version_220.png` reference, Finalist Professor Program, returned 404 and has been removed from the HTML). The variant-symbol step keeps successful downloads and reports `variant_icons_unavailable` filenames without aborting the full refresh. Originals are retried on subsequent runs; missing files receive a neutral source-ID SVG fallback from the public badge endpoint with `Cache-Control: no-store`. Fallbacks are never written as downloaded originals.

The variant-symbol refresh follows the current saved HTML rather than requiring every historically known variant: removing an image reference skips that download without failing the step or deleting existing cached assets.

Production frontend nginx uses `location ^~ /api/` so API requests, including PNG variant badges under `/api/public/variant-icons/`, always reach the backend. Without `^~`, the static-file extension regex intercepts PNG API URLs and returns a frontend filesystem 404; Standard/Reverse SVG badges are unaffected by that regex. Backend response cache headers apply to API badges rather than the immutable frontend-asset policy. The nginx configuration is copied into the production frontend image, so changing it requires rebuilding and recreating that service.

### Card text enrichment

`domains/catalog/refresh/card_details.py` adds the exclusive `import_card_details` admin refresh step after HTML import. TCGdex REST JSON is cached under `backend/data/card-details/<language>/` (set index, set cards, and individual cards); existing snapshots are reused on reruns. Details are persisted in `card_catalog.details` and served by the existing authenticated catalog endpoints. The shared modal fetches `GET /api/catalog/{id}` on opening, including for collection/deck cards. The migration `af781bc89201_add_card_details.py` adds the nullable JSON column, applied by normal Docker startup. This adds a third-party network exception for admin enrichment only; browsing continues to use local Postgres and assets.

The main Sets inline completion filters load catalog-wide rarity options and existing `GET /api/catalog/variant-types` non-standard print options (adding Standard first), then requests `GET /api/catalog/sets` with repeated `rarity` and exact `variant_type` parameters. Empty eligible selections return null completion and render N/A.
Backend regression coverage in `backend/tests/catalog/test_set_completion.py` checks exact print ownership, rarity combinations, secret/non-numeric numbering, and N/A eligibility.

`frontend/src/app/components/sets/set-detail/set-detail.component.spec.ts` covers personal and public Standard completion when a card is owned only in another print, and public multi-print filtering/counting in grid and checklist views.

Personal and public set pages share `SetFiltersComponent` and `SetCardGridComponent`. `util/set-filter-defaults.util.ts` supplies the initial rarity and print selections for the Sets overview and both individual set pages. `util/variant-display.util.ts` supplies print selection, layout, and exact-print duplicate filtering helpers; page adapters retain authenticated vs. token-scoped data/image access.
