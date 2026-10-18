
import { Component, EventEmitter, OnInit, Output, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { CardCatalogVariant, VARIANT_LABELS, VariantType } from '../../../models/card.model';
import { Deck } from '../../../models/deck.model';
import { CardsService } from '../../../services/cards.service';
import { CatalogService } from '../../../services/catalog.service';
import { CollectionAddEntry, CollectionAddListService } from '../../../services/collection-add-list.service';
import { DecksService } from '../../../services/decks.service';
import { ToastService } from '../../../services/toast.service';
import { CardDisplayNamePipe } from '../../../util/card-display-name.pipe';

@Component({
  selector: 'app-collection-add-panel',
  imports: [FormsModule, TranslatePipe, CardDisplayNamePipe],
  templateUrl: './collection-add-panel.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './collection-add-panel.component.scss',
})
export class CollectionAddPanelComponent implements OnInit {
  @Output() added = new EventEmitter<void>();

  entries: CollectionAddEntry[] = [];
  decks: Deck[] = [];
  selectedDeckId: number | null = null;
  submitting = false;
  expanded = false;
  /** Available print variants per catalog card (see card_catalog_variants),
   * fetched lazily as entries appear -- drives the per-entry variant
   * dropdown. Keyed by catalogId. */
  variantsByCard: Record<number, VariantType[]> = {};

  constructor(
    private readonly collectionAddListService: CollectionAddListService,
    private readonly cardsService: CardsService,
    private readonly catalogService: CatalogService,
    private readonly decksService: DecksService,
    private readonly toastService: ToastService,
    private readonly translate: TranslateService,
  ) {}

  ngOnInit(): void {
    this.collectionAddListService.entries.subscribe((entries) => {
      this.entries = entries;
      for (const entry of entries) {
        this.loadVariantsFor(entry.catalogId);
      }
    });
    this.decksService
      .list()
      .subscribe((decks) => (this.decks = decks.filter((d) => d.deck_type !== 'phantom')));
  }

  private loadVariantsFor(catalogId: number): void {
    if (this.variantsByCard[catalogId]) {
      return;
    }
    this.catalogService.getCardVariants(catalogId).subscribe((variants: CardCatalogVariant[]) => {
      this.variantsByCard[catalogId] = variants.map((v) => v.variant_type);
    });
  }

  variantOptionsFor(entry: CollectionAddEntry): VariantType[] {
    return this.variantsByCard[entry.catalogId] ?? ['standard'];
  }

  variantLabel(v: VariantType): string {
    return VARIANT_LABELS[v];
  }

  increment(entry: CollectionAddEntry): void {
    this.collectionAddListService.updateQuantity(entry.key, entry.quantity + 1);
  }

  decrement(entry: CollectionAddEntry): void {
    this.collectionAddListService.updateQuantity(entry.key, entry.quantity - 1);
  }

  onVariantChange(entry: CollectionAddEntry, variantType: VariantType): void {
    this.collectionAddListService.setVariant(entry.key, variantType, false);
  }

  toggleAllVariants(entry: CollectionAddEntry, allVariants: boolean): void {
    this.collectionAddListService.setVariant(entry.key, entry.variantType, allVariants);
  }

  removeEntry(entry: CollectionAddEntry): void {
    this.collectionAddListService.remove(entry.key);
  }

  toggleExpanded(): void {
    this.expanded = !this.expanded;
  }

  clearList(): void {
    this.collectionAddListService.clear();
  }

  addToCollection(): void {
    if (this.entries.length === 0) {
      return;
    }
    this.submitting = true;
    const deckId = this.selectedDeckId;
    this.cardsService
      .bulkAdd({
        items: this.entries.map((e) => ({
          catalog_id: e.catalogId,
          variant_type: e.variantType,
          quantity: e.quantity,
          all_variants: e.allVariants,
        })),
        deck_id: deckId,
      })
      .subscribe({
        next: () => {
          this.submitting = false;
          const totalQuantity = this.entries.reduce((sum, e) => sum + e.quantity, 0);
          this.toastService.show(
            deckId
              ? this.translate.instant('panel.addedToCollectionWithDeck', {
                  unique: this.entries.length,
                  total: totalQuantity,
                  count: this.entries.length,
                  deckName: this.deckName(deckId),
                })
              : this.translate.instant('panel.addedToCollection', {
                  unique: this.entries.length,
                  total: totalQuantity,
                }),
          );
          this.collectionAddListService.clear();
          this.selectedDeckId = null;
          this.added.emit();
        },
        error: (err) => {
          this.submitting = false;
          this.toastService.show(err?.error?.detail ?? this.translate.instant('panel.addToCollectionFailed'), 'error');
        },
      });
  }

  private deckName(deckId: number): string {
    return this.decks.find((d) => d.id === deckId)?.name ?? this.translate.instant('panel.theSelectedDeck');
  }
}
