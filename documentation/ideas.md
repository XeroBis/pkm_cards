# Ideas & Future Possibilities

These are not planned — they're options to revisit if the project evolves.

## Data & Import

- **CSV export/import:** a spreadsheet-friendly alternative to the JSON collection/deck export-import (see `decisions.md`) — useful for bulk-editing quantities in a spreadsheet rather than one card at a time
- **Converter as a front door for collection import:** the TCGplayer ↔ Cardmarket decklist converter (see `features.md`'s "Decklist Converter") only converts text today — a future extension could let its matched cards be added straight to the collection, the way "Create a deck"'s paste option (see `features.md`'s "Deck Management") already does for decks

## Deck Features

- **Deck legality check:** flag cards that are not in the current Standard/Expanded format rotation
- **Deck notes / strategy:** a richer text field per deck for writing down the intended strategy
- **Variant-aware deck allocation:** now that ownership is split per print variant (`card_variant_quantities` — see `data-model.md`'s "Reverse Holo Variant Types" in `decisions.md`), `deck_cards` could track which specific variant's copies a deck holds instead of drawing from the card's summed total. Scoped out when variant tracking was added: it touches the 60-card/4-copy checks, deck history, deck export/import, deck upgrade drafts, and combat snapshots, and today's variant split (standard/reverse/reverse Poké Ball/reverse Master Ball) has no gameplay meaning, so the added complexity wasn't worth it for a first version

## Collection Features

- **Wishlist / want list:** flag cards you don't own yet but want
- **Card condition tracking:** NM, LP, MP, HP, Damaged — useful if trading
- **Trade tracking:** mark cards as "available for trade" vs "keeping"
- **Value estimation:** integrate with a price source (TCGPlayer) to estimate collection value

## Statistics

- **Deck & user combat stats page:** a dedicated stats page showing win/loss records and other combat performance metrics, both per-deck and per-user

## Infrastructure

- **Dark mode:** simple CSS addition, low effort, high quality of life

## UI Polish

- **Drag-and-drop deck builder:** visual card slots for building a deck
- **Search / autocomplete:** when adding a card to a deck, fuzzy search the collection
- **Variant icon strip on Set detail tiles:** a row of per-variant icons (original Pokécardex badges cached under `backend/data/variant-icons/`) under each standard-grid tile, colored with a count when owned and dimmed when missing, to see a card's variant ownership without switching to the grouped `both` grid or the checklist. Considered alongside the card number badge / grouped variants / checklist (see `features.md`'s "Set detail") and set aside in favor of those
