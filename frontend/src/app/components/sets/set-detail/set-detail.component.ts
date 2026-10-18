import { SetFiltersComponent } from '../set-filters/set-filters.component';
import { CommonModule } from '@angular/common';
import { Component, OnDestroy, OnInit, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { forkJoin, Subject, Subscription } from 'rxjs';
import { debounceTime } from 'rxjs/operators';

import {
  Card,
  CardCatalogEntry,
  CardCatalogVariant,
  CardSet,
  SHARE_DURATION_OPTIONS,
  Share,
  VARIANT_LABELS,
  VariantType,
} from '../../../models/card.model';
import { CardsService } from '../../../services/cards.service';
import { CatalogService } from '../../../services/catalog.service';
import { SharesService } from '../../../services/shares.service';
import { ToastService } from '../../../services/toast.service';
import { CardDisplayNamePipe } from '../../../util/card-display-name.pipe';
import { matchesCatalogSearch, parseAnchoredSearch } from '../../../util/pokemon-translations.util';
import {
  rarityCategory,
  rawRaritiesForCategory,
  sortRarityCategories,
} from '../../../util/rarity-category.util';
import { rarityIconUrl } from '../../../util/rarity-icons.util';
import { DEFAULT_SET_RARITIES, DEFAULT_SET_VARIANTS } from '../../../util/set-filter-defaults.util';
import { variantIconUrl } from '../../../util/variant-icons.util';
import { CardDetailComponent } from '../../shared/card-detail/card-detail.component';
import { SetCardGridComponent, SetGridAdapter } from '../set-card-grid/set-card-grid.component';
import { ModalComponent } from '../../shared/modal/modal.component';
import { buildVariantTiles, completionPercent, VariantDisplayMode, printSelectionMode, selectDisplayedPrints } from '../../../util/variant-display.util';

const VIEW_STORAGE_KEY = 'setDetailView';

function readStoredView(): 'grid' | 'checklist' | 'binder' {
  try {
    const view = localStorage.getItem(VIEW_STORAGE_KEY);
    return view === 'checklist' || view === 'binder' ? view : 'grid';
  } catch {
    return 'grid';
  }
}

@Component({
  selector: 'app-set-detail',
  imports: [
    CommonModule,
    FormsModule,
    RouterLink,
    CardDetailComponent,
    SetCardGridComponent,
    SetFiltersComponent,
    ModalComponent,
    CardDisplayNamePipe,
    TranslatePipe,
  ],
  templateUrl: './set-detail.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './set-detail.component.scss',
})
export class SetDetailComponent implements OnInit, OnDestroy {
  setCode = '';
  setName = '';
  cards: CardCatalogEntry[] = [];
  ownedCards = new Map<number, Card>();
  pendingIds = new Set<number>();
  loading = true;

  detailCard: CardCatalogEntry | null = null;

  exportModalOpen = false;
  exportingMissing = false;
  exportSelectedRarities = new Set<string>();
  exportFormat: 'tcgplayer' | 'cardmarket' = 'cardmarket';
  exportLanguage: 'en' | 'fr' = 'en';
  exportExcludeInDeck = false;
  exportVariantType: VariantType = 'standard';
  readonly exportVariantLabels = VARIANT_LABELS;
  readonly exportVariantIcon = variantIconUrl;

  get exportVariantTypes(): VariantType[] {
    return [...new Set(this.cards.flatMap(card => card.variants.map(variant => variant.variant_type)))];
  }

  selectedVariants: VariantType[] = [...DEFAULT_SET_VARIANTS];

  onRaritiesChange(rarities: Set<string>): void {
    this.selectedRarities = rarities;
    this.recomputeFilteredCards();
  }

  onVariantsChange(variants: VariantType[]): void {
    this.selectedVariants = variants;
    this.variantDisplayMode = printSelectionMode(variants);
    this.recomputeFilteredCards();
  }

  search = '';
  selectedRarities = new Set(DEFAULT_SET_RARITIES);
  excludeInDeck = false;
  missingOnly = false;
  duplicatesOnly = false;
  /** Selected print controls the grid layout. */
  variantDisplayMode: VariantDisplayMode = printSelectionMode(this.selectedVariants);

  /** Grid, checklist, or nine-pocket binder. Remembered per browser. */
  view: 'grid' | 'checklist' | 'binder' = readStoredView();

  /** Recomputed explicitly (debounced on filterChange$ for the search box)
   * rather than as a template getter -- see collection.component.ts's
   * filteredCards for why a getter re-run on every change-detection cycle
   * over the whole set was the cause of multi-second typing lag. */
  filteredCards: CardCatalogEntry[] = [];

  /** Only the logo/symbol paths matter here -- fetched via listSets() since
   * GET /api/catalog/sets/{code}/cards doesn't carry them (see main.py's
   * /card-images/ mount and GET /api/catalog/sets's docstring). */
  setInfo: Pick<CardSet, 'logo_path' | 'logo_path_fr' | 'symbol_path'> | null = null;
  private readonly filterChange$ = new Subject<void>();
  private filterChangeSubscription?: Subscription;

  shareModalOpen = false;
  shareDurationOptions = SHARE_DURATION_OPTIONS;
  shareDurationDays = 7;
  creatingShare = false;
  createdShare: Share | null = null;

  readonly gridAdapter: SetGridAdapter<CardCatalogEntry> = {
    variants: (card) => this.displayedVariants(card),
    number: (card) => this.cardNumberLabel(card),
    secret: (card) => this.isSecretNumber(card),
    image: (card, variant) => variant ? this.variantTileImageUrl(card, variant) : this.thumbnailUrl(card),
    quantity: (card, variant) => variant ? this.variantTileOwnedQuantity(card, variant) : this.quantityOwned(card),
    reverse: (card) => this.reverseQuantity(card),
    open: (card, variant) => this.openDetail(card, variant),
  };

  constructor(
    private readonly route: ActivatedRoute,
    private readonly catalogService: CatalogService,
    private readonly cardsService: CardsService,
    private readonly sharesService: SharesService,
    private readonly toastService: ToastService,
    private readonly translate: TranslateService,
  ) {}

  ngOnInit(): void {
    this.setCode = this.route.snapshot.paramMap.get('setCode') ?? '';
    forkJoin({
      cards: this.catalogService.getSetCards(this.setCode),
      owned: this.cardsService.list(this.setCode),
    }).subscribe(({ cards, owned }) => {
      this.cards = cards;
      this.setName = cards[0]?.set_name ?? this.setCode;
      this.ownedCards = new Map(owned.map((card) => [card.catalog_id, card]));
      this.loading = false;
      this.recomputeFilteredCards();
    });
    this.catalogService.listSets().subscribe((sets) => {
      this.setInfo = sets.find((s) => s.set_code === this.setCode) ?? null;
    });
    this.filterChangeSubscription = this.filterChange$.pipe(debounceTime(200)).subscribe(() => {
      this.recomputeFilteredCards();
    });
  }

  ngOnDestroy(): void {
    this.filterChangeSubscription?.unsubscribe();
  }

  onSearchChange(value: string): void {
    this.search = value;
    this.filterChange$.next();
  }

  /** Standard-grid ownership checks the exact Standard print, matching
   * the main Sets completion filter and the quantity controls. */
  quantityOwned(entry: CardCatalogEntry): number {
    const card = this.ownedCards.get(entry.id);
    if (!card) {
      return 0;
    }
    const allocated = this.excludeInDeck ? this.allocatedVariantQuantity(card, 'standard') : 0;
    return Math.max(0, this.variantQuantity(card, 'standard') - allocated);
  }

  toggleExcludeInDeck(): void {
    this.excludeInDeck = !this.excludeInDeck;
    this.recomputeFilteredCards();
  }

  toggleDuplicatesOnly(): void {
    this.duplicatesOnly = !this.duplicatesOnly;
    this.recomputeFilteredCards();
  }

  toggleMissingOnly(): void {
    this.missingOnly = !this.missingOnly;
    this.recomputeFilteredCards();
  }

  setView(view: 'grid' | 'checklist' | 'binder'): void {
    this.view = view;
    this.recomputeFilteredCards();
    try {
      localStorage.setItem(VIEW_STORAGE_KEY, view);
    } catch {
      // Storage unavailable -- the choice just won't persist.
    }
  }

  /** True when every print variant is on screen (grouped 'both' grid or the
   * checklist), so the header counts variant prints instead of cards. */
  private get countsVariants(): boolean {
    return this.view === 'checklist' || this.variantDisplayMode !== 'standard';
  }

  /** "012/191"-style label: zero-padded to the set total's width, like the
   * printed card. Non-numeric numbers (promos) are shown as-is. */
  cardNumberLabel(entry: CardCatalogEntry): string {
    if (!/^\d+$/.test(entry.card_number) || !entry.card_count) {
      return entry.card_number;
    }
    const total = String(entry.card_count);
    return `${entry.card_number.padStart(total.length, '0')}/${total}`;
  }

  /** Numbered past the set's official count -- secret/ultra rares, same
   * "normal numbering" gate as data-model.md's completion_percent. */
  isSecretNumber(entry: CardCatalogEntry): boolean {
    return /^\d+$/.test(entry.card_number) && !!entry.card_count && Number(entry.card_number) > entry.card_count;
  }

  /** One entry per (card, variant) pair among filteredCards' own
   * card_catalog_variants -- the unit the header counts whenever every
   * variant is on screen (see countsVariants). */
  private get variantTiles(): { entry: CardCatalogEntry; variant: CardCatalogVariant }[] {
    return buildVariantTiles(this.filteredCards, (entry) => this.displayedVariants(entry));
  }

  /** Header card count: unique cards in the standard grid, variant prints
   * in the grouped 'both' grid and the checklist -- see features.md's
   * "Show variants toggle". */
  get displayedCount(): number {
    return this.countsVariants ? this.variantTiles.length : this.filteredCards.length;
  }

  get displayedCompletionPercent(): number {
    if (!this.countsVariants) {
      return this.filteredCompletionPercent;
    }
    const tiles = this.variantTiles;
    const owned = tiles.filter((t) => this.variantTileOwnedQuantity(t.entry, t.variant) > 0).length;
    return completionPercent(owned, tiles.length);
  }

  /** 'standard' reuses the catalog's own image_path (that's the print it
   * comes from, no separate pokecardex scan needed). Every other variant --
   * including 'reverse', which does have its own genuinely distinct
   * pokecardex scan despite being scraped the same way as 'standard' used
   * to be assumed -- uses its own image_path_fr/us (preferring the
   * account's language same as card_name.service's currentLang check,
   * falling back to whichever language actually resolved), falling back to
   * the catalog image only if that variant hasn't been scraped yet. */
  variantTileImageUrl(entry: CardCatalogEntry, variant: CardCatalogVariant): string {
    if (variant.variant_type === 'standard') {
      return this.imageUrl(entry);
    }
    const preferred = this.translate.currentLang() === 'fr' ? variant.image_path_fr : variant.image_path_us;
    const path = preferred ?? variant.image_path_fr ?? variant.image_path_us;
    return path ? this.catalogService.variantImageUrl(path) : this.imageUrl(entry);
  }

  displayedVariants(entry: CardCatalogEntry): CardCatalogVariant[] {
    return selectDisplayedPrints(entry.variants, this.selectedVariants, this.duplicatesOnly,
      variant => this.ownedVariantQuantity(entry, variant)).filter(variant =>
        !this.missingOnly || (!this.countsVariants ? this.quantityOwned(entry) : this.variantTileOwnedQuantity(entry, variant)) <= 0);
  }

  variantTileOwnedQuantity(entry: CardCatalogEntry, variant: CardCatalogVariant): number {
    const card = this.ownedCards.get(entry.id);
    if (!card) {
      return 0;
    }
    const allocated = this.excludeInDeck ? this.allocatedVariantQuantity(card, variant.variant_type) : 0;
    return Math.max(0, this.variantQuantity(card, variant.variant_type) - allocated);
  }

  private ownedVariantQuantity(entry: CardCatalogEntry, variant: CardCatalogVariant): number {
    const card = this.ownedCards.get(entry.id);
    return card ? this.variantQuantity(card, variant.variant_type) : 0;
  }

  /** Adjusts this specific variant's owned quantity, mirroring stepQuantity
   * but generalized to any variant_type -- used by the grouped per-variant
   * tiles in 'both' mode and the checklist's steppers, the only places
   * reverse/ball-pattern quantities are editable (the standard-mode grid
   * only steps the standard print). */
  stepVariantQuantity(entry: CardCatalogEntry, variant: CardCatalogVariant, delta: number, event: Event): void {
    event.stopPropagation();
    if (this.pendingIds.has(entry.id)) {
      return;
    }
    const existing = this.ownedCards.get(entry.id);

    if (!existing) {
      if (delta <= 0) {
        return;
      }
      this.pendingIds.add(entry.id);
      this.cardsService.add({ catalog_id: entry.id, variant_type: variant.variant_type, quantity: 1 }).subscribe({
        next: (card) => {
          this.pendingIds.delete(entry.id);
          this.ownedCards.set(entry.id, card);
          this.recomputeFilteredCards();
          this.toastService.show(this.translate.instant('sets.addedCard', { name: card.name }));
        },
        error: (err) => {
          this.pendingIds.delete(entry.id);
          this.toastService.show(
            err?.error?.detail ?? this.translate.instant('sets.addCardFailed'),
            'error',
          );
        },
      });
      return;
    }

    const next = this.variantQuantity(existing, variant.variant_type) + delta;
    if (next < 0) {
      return;
    }
    this.pendingIds.add(entry.id);
    this.cardsService
      .update(existing.id, {
        variant_type: variant.variant_type,
        quantity: next,
      })
      .subscribe({
        next: (updated) => {
          this.pendingIds.delete(entry.id);
          if (!updated) {
            this.ownedCards.delete(entry.id);
            this.recomputeFilteredCards();
            return;
          }
          this.ownedCards.set(entry.id, updated);
          this.recomputeFilteredCards();
        },
        error: (err) => {
          this.pendingIds.delete(entry.id);
          this.toastService.show(
            err?.error?.detail ?? this.translate.instant('sets.updateQuantityFailed'),
            'error',
          );
        },
      });
  }

  isPending(entry: CardCatalogEntry): boolean {
    return this.pendingIds.has(entry.id);
  }

  /** Displayed quantity across non-Standard prints, matching grouped tiles. */
  reverseQuantity(entry: CardCatalogEntry): number {
    const card = this.ownedCards.get(entry.id);
    if (!card) {
      return 0;
    }
    return card.variants
      .filter((v) => v.variant_type !== 'standard')
      .reduce((sum, v) => sum + Math.max(0,
        v.quantity - (this.excludeInDeck ? this.allocatedVariantQuantity(card, v.variant_type) : 0)), 0);
  }

  private allocatedVariantQuantity(card: Card, variantType: VariantType): number {
    return card.allocated_variants?.[variantType] ?? 0;
  }

  private variantQuantity(card: Card, variantType: VariantType): number {
    return card.variants.find((v) => v.variant_type === variantType)?.quantity ?? 0;
  }

  /** Distinct rarity *categories* present in this set (see
   * rarity-category.util.ts -- several raw rarity strings collapse onto the
   * same category, e.g. "Rare Holo ex"/"LEGEND" both show as "Ultra Rare"),
   * ordered common -> rare -- scoped to the set rather than the full
   * catalog's ~40 raw rarities, so the filter row only ever shows buttons
   * that can actually narrow this grid, one per distinct icon/button shown. */
  get availableRarities(): string[] {
    const seen = new Set<string>();
    for (const card of this.cards) {
      if (card.rarity) {
        seen.add(rarityCategory(card.rarity));
      }
    }
    return sortRarityCategories(seen);
  }

  private recomputeFilteredCards(): void {
    const { term: numberTerm } = parseAnchoredSearch(this.search.trim().toLowerCase());
    this.filteredCards = this.cards.filter((card) => {
      if (this.displayedVariants(card).length === 0) {
        return false;
      }
      const category = card.rarity ? rarityCategory(card.rarity) : null;
      if (this.selectedRarities.size > 0 && (!category || !this.selectedRarities.has(category))) {
        return false;
      }
      if (!this.search.trim()) {
        return true;
      }
      const matchesNumber = !!numberTerm && card.card_number.toLowerCase().includes(numberTerm);
      return matchesNumber || matchesCatalogSearch(card.name, this.search);
    });
  }

  /** Completion over filteredCards (not the full set) so the header bar
   * updates live as the rarity/search filters narrow the grid. */
  get filteredCompletionPercent(): number {
    const filtered = this.filteredCards;
    if (filtered.length === 0) {
      return 0;
    }
    const owned = filtered.filter((card) => this.quantityOwned(card) > 0).length;
    return Math.round((owned / filtered.length) * 100);
  }

  rarityIcon(rarity: string): string {
    return rarityIconUrl(rarity);
  }

  /** No icon dropped in for this rarity yet (frontend/public/rarity-icons is
   * filled in incrementally) -- hide the broken image and fall back to the
   * text badge sitting right behind it in the template. */
  onRarityIconError(event: Event): void {
    const img = event.target as HTMLImageElement;
    img.style.display = 'none';
    img.nextElementSibling?.classList.add('visible');
  }

  /** Adjusts (or creates/deletes) the collection row for this catalog card
   * directly from the set's card grid -- stops propagation so it doesn't
   * also trigger openDetail() on the tile underneath. */
  stepQuantity(entry: CardCatalogEntry, delta: number, event: Event): void {
    event.stopPropagation();
    if (this.pendingIds.has(entry.id)) {
      return;
    }
    const existing = this.ownedCards.get(entry.id);

    if (!existing) {
      if (delta <= 0) {
        return;
      }
      this.pendingIds.add(entry.id);
      this.cardsService.add({ catalog_id: entry.id, quantity: 1 }).subscribe({
        next: (card) => {
          this.pendingIds.delete(entry.id);
          this.ownedCards.set(entry.id, card);
          this.recomputeFilteredCards();
          this.toastService.show(this.translate.instant('sets.addedCard', { name: card.name }));
        },
        error: (err) => {
          this.pendingIds.delete(entry.id);
          this.toastService.show(
            err?.error?.detail ?? this.translate.instant('sets.addCardFailed'),
            'error',
          );
        },
      });
      return;
    }

    const next = this.variantQuantity(existing, 'standard') + delta;
    if (next < 0) {
      this.pendingIds.delete(entry.id);
      return;
    }
    this.pendingIds.add(entry.id);

    this.cardsService
      .update(existing.id, {
        variant_type: 'standard',
        quantity: next,
      })
      .subscribe({
        next: (updated) => {
          this.pendingIds.delete(entry.id);
          if (!updated) {
            this.ownedCards.delete(entry.id);
            this.recomputeFilteredCards();
            this.toastService.show(this.translate.instant('sets.removedCard', { name: existing.name }));
            return;
          }
          this.ownedCards.set(entry.id, updated);
          this.recomputeFilteredCards();
        },
        error: (err) => {
          this.pendingIds.delete(entry.id);
          this.toastService.show(
            err?.error?.detail ?? this.translate.instant('sets.updateQuantityFailed'),
            'error',
          );
        },
      });
  }

  thumbnailUrl(entry: CardCatalogEntry): string {
    return this.catalogService.thumbnailUrl(entry.image_path);
  }

  imageUrl(entry: CardCatalogEntry): string {
    return this.catalogService.imageUrl(entry.image_path);
  }

  detailImageUrl(): string {
    if (!this.detailCard) {
      return '';
    }
    return this.detailVariant
      ? this.variantTileImageUrl(this.detailCard, this.detailVariant)
      : this.imageUrl(this.detailCard);
  }

  /** French logo first (if the UI is in French), then the English logo,
   * then the symbol -- same fallback chain as the Sets list page. */
  private get logoCandidates(): string[] {
    if (!this.setInfo) {
      return [];
    }
    const logos =
      this.translate.currentLang() === 'fr'
        ? [this.setInfo.logo_path_fr, this.setInfo.logo_path]
        : [this.setInfo.logo_path];
    return [...logos, this.setInfo.symbol_path]
      .filter((path): path is string => !!path)
      .map((path) => this.catalogService.imageUrl(path));
  }

  logoUrl(): string {
    return this.logoCandidates[0] ?? '';
  }

  onLogoError(event: Event): void {
    const candidates = this.logoCandidates;
    const img = event.target as HTMLImageElement;
    const next = Number(img.dataset['fallbackIdx'] ?? '0') + 1;
    if (next < candidates.length) {
      img.dataset['fallbackIdx'] = String(next);
      img.src = candidates[next];
    } else {
      img.style.visibility = 'hidden';
    }
  }

  toggleExportRarity(rarity: string): void {
    if (this.exportSelectedRarities.has(rarity)) {
      this.exportSelectedRarities.delete(rarity);
    } else {
      this.exportSelectedRarities.add(rarity);
    }
  }

  isExportRarityActive(rarity: string): boolean {
    return this.exportSelectedRarities.has(rarity);
  }

  isAllExportRaritiesActive(): boolean {
    return this.exportSelectedRarities.size === 0;
  }

  clearExportRarities(): void {
    this.exportSelectedRarities.clear();
  }

  toggleExportExcludeInDeck(): void {
    this.exportExcludeInDeck = !this.exportExcludeInDeck;
  }

  /** Copies a TCGplayer/PTCGL- or Cardmarket-format decklist (per
   * exportFormat) of every card in this set not owned at all to the
   * clipboard, narrowed to exportSelectedRarities (empty = every rarity,
   * including secret/extra-numbered cards -- no numbering gate hides them),
   * rendered in exportLanguage, and -- when exportExcludeInDeck is on --
   * also treating copies allocated to a deck as unavailable (same rule as
   * the page's own "don't count cards in a deck" toggle, but a separate,
   * independent flag, same pattern as exportSelectedRarities vs.
   * selectedRarities) -- mirrors the deck export panel's copy-to-clipboard
   * pattern. */
  exportMissing(): void {
    this.exportingMissing = true;
    const rawRarities = [...this.exportSelectedRarities].flatMap((category) =>
      rawRaritiesForCategory(category),
    );
    this.catalogService
      .exportSetMissingText(
        this.setCode,
        rawRarities,
        this.exportFormat,
        this.exportLanguage,
        this.exportExcludeInDeck,
        this.exportVariantType,
      )
      .subscribe({
      next: (text) => {
        this.exportingMissing = false;
        if (!text) {
          this.toastService.show(this.translate.instant('sets.exportMissingEmpty'));
          return;
        }
        navigator.clipboard.writeText(text).then(
          () => {
            this.toastService.show(this.translate.instant('sets.exportMissingCopied'));
            this.exportModalOpen = false;
          },
          () => this.toastService.show(this.translate.instant('sets.exportMissingCopyFailed'), 'error'),
        );
      },
      error: () => {
        this.exportingMissing = false;
        this.toastService.show(this.translate.instant('sets.exportMissingFailed'), 'error');
      },
    });
  }

  openExportModal(): void {
    this.exportModalOpen = true;
  }

  closeExportModal(): void {
    this.exportModalOpen = false;
  }

  detailVariant: CardCatalogVariant | null = null;

  /** In 'both' mode the clicked tile passes its own variant explicitly; in
   * 'standard' mode there's no tile-level variant, so fall back to whichever
   * non-'standard' variant the user actually owns (if any) -- e.g. a card
   * owned only as Reverse should open showing the reverse scan, not the
   * standard one, even though its tile is the plain standard tile. */
  openDetail(entry: CardCatalogEntry, variant?: CardCatalogVariant): void {
    this.detailCard = entry;
    this.detailVariant = variant ?? this.ownedNonStandardVariant(entry);
  }

  private ownedNonStandardVariant(entry: CardCatalogEntry): CardCatalogVariant | null {
    const card = this.ownedCards.get(entry.id);
    if (!card || this.variantQuantity(card, 'standard') > 0) {
      return null;
    }
    return (
      entry.variants.find(
        (v) => v.variant_type !== 'standard' && this.variantQuantity(card, v.variant_type) > 0,
      ) ?? null
    );
  }

  closeDetail(): void {
    this.detailCard = null;
    this.detailVariant = null;
  }

  openShareModal(): void {
    this.createdShare = null;
    this.shareDurationDays = 7;
    this.shareModalOpen = true;
  }

  closeShareModal(): void {
    this.shareModalOpen = false;
  }

  /** See documentation/features.md's "Share a set" -- generates a public,
   * read-only link to this set for the chosen duration. Doesn't auto-close
   * the modal so there's time to copy the resulting link. */
  createShare(): void {
    this.creatingShare = true;
    this.sharesService.create({ set_code: this.setCode, duration_days: this.shareDurationDays }).subscribe({
      next: (share) => {
        this.creatingShare = false;
        this.createdShare = share;
      },
      error: () => {
        this.creatingShare = false;
        this.toastService.show(this.translate.instant('sets.shareCreateFailed'), 'error');
      },
    });
  }

  shareUrl(share: Share): string {
    return this.sharesService.shareUrl(share.token);
  }

  copyShareLink(share: Share): void {
    navigator.clipboard.writeText(this.shareUrl(share)).then(
      () => this.toastService.show(this.translate.instant('sets.shareLinkCopied')),
      () => this.toastService.show(this.translate.instant('sets.shareCopyFailed'), 'error'),
    );
  }
}
