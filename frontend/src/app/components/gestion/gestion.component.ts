import { CommonModule } from '@angular/common';
import { Component, ElementRef, OnDestroy, OnInit, ViewChild, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subject, Subscription } from 'rxjs';
import { debounceTime } from 'rxjs/operators';

import { CollectionHistoryEntry } from '../../models/card.model';
import { CardsService } from '../../services/cards.service';
import { CatalogService } from '../../services/catalog.service';
import { CombatsService } from '../../services/combats.service';
import { DeckListService } from '../../services/deck-list.service';
import { DecksService } from '../../services/decks.service';
import { PurchasesService } from '../../services/purchases.service';
import { ToastService } from '../../services/toast.service';
import { CardDisplayNamePipe } from '../../util/card-display-name.pipe';
import { downloadBlob } from '../../util/download';
import { GestionActionComponent } from '../shared/gestion-action/gestion-action.component';
import { ModalComponent } from '../shared/modal/modal.component';

type DeleteAllTarget = 'collection' | 'decks' | 'combats' | 'purchases';

@Component({
  selector: 'app-gestion',
  imports: [
    CommonModule,
    FormsModule,
    RouterLink,
    TranslatePipe,
    GestionActionComponent,
    ModalComponent,
    CardDisplayNamePipe,
  ],
  templateUrl: './gestion.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './gestion.component.scss',
})
export class GestionComponent implements OnInit, OnDestroy {
  @ViewChild('historySentinel')
  set historySentinel(el: ElementRef<HTMLElement> | undefined) {
    this.historyObserver?.disconnect();
    if (el) {
      this.historyObserver ??= new IntersectionObserver((entries) => {
        if (entries[0]?.isIntersecting) {
          this.loadMoreHistory();
        }
      });
      this.historyObserver.observe(el.nativeElement);
    }
  }

  // --- Collection ---
  exportingCollection = false;
  importingCollection = false;
  historyOpen = false;
  historyItems: CollectionHistoryEntry[] = [];
  historyTotal = 0;
  historyPage = 1;
  historyLoading = false;
  historyLoadingMore = false;
  historySearch = '';
  private historyObserver?: IntersectionObserver;
  private readonly historySearchChange$ = new Subject<void>();
  private historySearchSubscription?: Subscription;

  // --- Decks ---
  importingDeck = false;
  exportingAllDecks = false;
  importingAllDecks = false;

  // --- Combats ---
  exportingAllCombats = false;
  importingAllCombats = false;

  // --- Purchases ---
  exportingAllPurchases = false;
  importingAllPurchases = false;

  // --- Delete-all (shared across Collection/Decks/Combats/Purchases) ---
  deleteAllTarget: DeleteAllTarget | null = null;
  deleteAllStep: 0 | 1 | 2 = 0;
  deleteAllCountLoading = false;
  deleteAllCount = 0;
  deleteAllQty = 0;
  deletingAll = false;

  constructor(
    private readonly catalogService: CatalogService,
    private readonly cardsService: CardsService,
    private readonly decksService: DecksService,
    private readonly combatsService: CombatsService,
    private readonly purchasesService: PurchasesService,
    private readonly deckListService: DeckListService,
    private readonly toastService: ToastService,
    private readonly translate: TranslateService,
  ) {}

  ngOnInit(): void {
    this.historySearchSubscription = this.historySearchChange$.pipe(debounceTime(300)).subscribe(() => {
      this.historyItems = [];
      this.historyTotal = 0;
      this.loadHistoryPage(1);
    });
  }

  ngOnDestroy(): void {
    this.historySearchSubscription?.unsubscribe();
  }

  // ============ Collection ============

  exportCollection(): void {
    this.exportingCollection = true;
    this.cardsService.exportCollection().subscribe({
      next: (blob) => {
        this.exportingCollection = false;
        downloadBlob(blob, 'collection.json');
      },
      error: () => {
        this.exportingCollection = false;
        this.toastService.show(this.translate.instant('collection.exportFailed'), 'error');
      },
    });
  }

  importCollection(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) {
      return;
    }

    this.importingCollection = true;
    this.cardsService.importCollection(file).subscribe({
      next: (result) => {
        this.importingCollection = false;
        this.toastService.show(
          this.translate.instant('collection.imported', {
            unique: result.imported,
            total: result.imported_quantity,
          }),
        );
        input.value = '';
      },
      error: (err) => {
        this.importingCollection = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('collection.importFailed'), 'error');
        input.value = '';
      },
    });
  }

  openHistory(): void {
    this.historyOpen = true;
    this.historySearch = '';
    this.historyItems = [];
    this.historyPage = 1;
    this.historyTotal = 0;
    this.loadHistoryPage(1);
  }

  closeHistory(): void {
    this.historyOpen = false;
    this.historyObserver?.disconnect();
  }

  onHistorySearchChange(): void {
    this.historySearchChange$.next();
  }

  get hasMoreHistory(): boolean {
    return this.historyItems.length < this.historyTotal;
  }

  loadMoreHistory(): void {
    if (this.historyLoading || this.historyLoadingMore || !this.hasMoreHistory) {
      return;
    }
    this.loadHistoryPage(this.historyPage + 1, true);
  }

  loadHistoryPage(page: number, append = false): void {
    if (append) {
      this.historyLoadingMore = true;
    } else {
      this.historyLoading = true;
    }
    this.cardsService.history(page, 50, this.historySearch.trim() || undefined).subscribe({
      next: (result) => {
        this.historyItems = append ? [...this.historyItems, ...result.items] : result.items;
        this.historyTotal = result.total;
        this.historyPage = result.page;
        this.historyLoading = false;
        this.historyLoadingMore = false;
      },
      error: () => {
        this.historyLoading = false;
        this.historyLoadingMore = false;
        this.toastService.show(this.translate.instant('collection.loadHistoryFailed'), 'error');
      },
    });
  }

  imageUrlFor(imagePath: string): string {
    return this.catalogService.thumbnailUrl(imagePath);
  }

  historyActionLabel(entry: CollectionHistoryEntry): string {
    switch (entry.action) {
      case 'added':
        return 'Added';
      case 'increased':
        return 'Increased';
      case 'decreased':
        return 'Decreased';
      case 'removed':
        return 'Removed';
    }
  }

  historyQuantityLabel(entry: CollectionHistoryEntry): string {
    if (entry.action === 'added') {
      return `${entry.new_quantity}`;
    }
    if (entry.action === 'removed') {
      return `${entry.old_quantity} → 0`;
    }
    return `${entry.old_quantity} → ${entry.new_quantity}`;
  }

  // ============ Decks ============

  importDeck(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) {
      return;
    }

    this.importingDeck = true;
    this.decksService.importDeck(file).subscribe({
      next: (deck) => {
        this.importingDeck = false;
        this.toastService.show(this.translate.instant('decks.importedDeck', { name: deck.name }));
        input.value = '';
      },
      error: (err) => {
        this.importingDeck = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('decks.importDeckFailed'), 'error');
        input.value = '';
      },
    });
  }

  exportAllDecks(): void {
    this.exportingAllDecks = true;
    this.decksService.exportAllDecks().subscribe({
      next: (blob) => {
        this.exportingAllDecks = false;
        downloadBlob(blob, 'decks.json');
      },
      error: (err) => {
        this.exportingAllDecks = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('decks.exportDecksFailed'), 'error');
      },
    });
  }

  importAllDecks(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) {
      return;
    }

    this.importingAllDecks = true;
    this.decksService.importAllDecks(file).subscribe({
      next: (decks) => {
        this.importingAllDecks = false;
        this.toastService.show(
          this.translate.instant(decks.length === 1 ? 'decks.importedDecksCount' : 'decks.importedDecksCountPlural', {
            count: decks.length,
          }),
        );
        input.value = '';
      },
      error: (err) => {
        this.importingAllDecks = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('decks.importAllFailed'), 'error');
        input.value = '';
      },
    });
  }

  // ============ Combats ============

  exportAllCombats(): void {
    this.exportingAllCombats = true;
    this.combatsService.exportAll().subscribe({
      next: (blob) => {
        this.exportingAllCombats = false;
        downloadBlob(blob, 'combats.json');
      },
      error: (err) => {
        this.exportingAllCombats = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('combats.exportAllFailed'), 'error');
      },
    });
  }

  importAllCombats(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) {
      return;
    }

    this.importingAllCombats = true;
    this.combatsService.importAll(file).subscribe({
      next: (combats) => {
        this.importingAllCombats = false;
        this.toastService.show(
          this.translate.instant(combats.length === 1 ? 'combats.importedCombat' : 'combats.importedCombatPlural', {
            count: combats.length,
          }),
        );
        input.value = '';
      },
      error: (err) => {
        this.importingAllCombats = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('combats.importAllFailed'), 'error');
        input.value = '';
      },
    });
  }

  // ============ Purchases ============

  exportAllPurchases(): void {
    this.exportingAllPurchases = true;
    this.purchasesService.exportAll().subscribe({
      next: (blob) => {
        this.exportingAllPurchases = false;
        downloadBlob(blob, 'purchases.json');
      },
      error: (err) => {
        this.exportingAllPurchases = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('purchases.exportAllFailed'), 'error');
      },
    });
  }

  importAllPurchases(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) {
      return;
    }

    this.importingAllPurchases = true;
    this.purchasesService.importAll(file).subscribe({
      next: (purchases) => {
        this.importingAllPurchases = false;
        this.toastService.show(
          this.translate.instant(
            purchases.length === 1 ? 'purchases.importedPurchase' : 'purchases.importedPurchasePlural',
            { count: purchases.length },
          ),
        );
        input.value = '';
      },
      error: (err) => {
        this.importingAllPurchases = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('purchases.importAllFailed'), 'error');
        input.value = '';
      },
    });
  }

  // ============ Delete-all (shared) ============

  openDeleteAllConfirm(target: DeleteAllTarget): void {
    this.deleteAllTarget = target;
    this.deleteAllStep = 1;
  }

  proceedToFinalDeleteAllConfirm(): void {
    const target = this.deleteAllTarget;
    if (!target) {
      return;
    }
    this.deleteAllCountLoading = true;
    const counted = (count: number, qty = 0) => {
      this.deleteAllCountLoading = false;
      this.deleteAllCount = count;
      this.deleteAllQty = qty;
      this.deleteAllStep = 2;
    };
    switch (target) {
      case 'collection':
        this.cardsService.list().subscribe({
          next: (cards) => counted(cards.length, cards.reduce((sum, c) => sum + c.quantity, 0)),
          error: () => counted(0),
        });
        break;
      case 'decks':
        this.decksService.list().subscribe({
          next: (decks) => counted(decks.length),
          error: () => counted(0),
        });
        break;
      case 'combats':
        this.combatsService.list().subscribe({
          next: (combats) => counted(combats.length),
          error: () => counted(0),
        });
        break;
      case 'purchases':
        this.purchasesService.list().subscribe({
          next: (purchases) => counted(purchases.length),
          error: () => counted(0),
        });
        break;
    }
  }

  closeDeleteAllConfirm(): void {
    if (this.deletingAll) {
      return;
    }
    this.deleteAllStep = 0;
    this.deleteAllTarget = null;
  }

  get deleteAllTitleKey(): string {
    return this.deleteAllTarget === 'collection' ? 'collection.deleteAllConfirmTitle' : `${this.deleteAllTarget}.deleteAllTitle`;
  }

  get deleteAllConfirmBodyKey(): string {
    return this.deleteAllTarget === 'collection' ? 'collection.deleteAllConfirmBody' : `${this.deleteAllTarget}.deleteAllConfirmBody`;
  }

  get deleteAllFinalBodyKey(): string {
    return this.deleteAllTarget === 'collection' ? 'collection.deleteAllFinalBody' : `${this.deleteAllTarget}.deleteAllFinalBody`;
  }

  confirmDeleteAll(): void {
    const target = this.deleteAllTarget;
    if (!target) {
      return;
    }
    this.deletingAll = true;
    const done = () => {
      this.deletingAll = false;
      this.deleteAllStep = 0;
      this.deleteAllTarget = null;
    };
    const fail = (err: unknown, key: string) => {
      this.deletingAll = false;
      this.toastService.show(
        (err as { error?: { detail?: string } })?.error?.detail ?? this.translate.instant(key),
        'error',
      );
    };
    switch (target) {
      case 'collection':
        this.cardsService.deleteAll().subscribe({
          next: (result) => {
            this.toastService.show(
              this.translate.instant('collection.deletedAll', {
                cards: result.deleted_cards,
                decks: result.deleted_decks,
              }),
            );
            this.deckListService.clear();
            done();
          },
          error: (err) => fail(err, 'collection.deleteFailed'),
        });
        break;
      case 'decks':
        this.decksService.deleteAll().subscribe({
          next: (result) => {
            this.toastService.show(this.translate.instant('decks.deletedDecksCount', { count: result.deleted_decks }));
            done();
          },
          error: (err) => fail(err, 'decks.deleteAllFailed'),
        });
        break;
      case 'combats':
        this.combatsService.deleteAll().subscribe({
          next: (result) => {
            this.toastService.show(
              this.translate.instant('combats.deletedAllCombats', { count: result.deleted_combats }),
            );
            done();
          },
          error: (err) => fail(err, 'combats.deleteAllFailed'),
        });
        break;
      case 'purchases':
        this.purchasesService.deleteAll().subscribe({
          next: (result) => {
            this.toastService.show(
              this.translate.instant('purchases.deletedAllPurchases', { count: result.deleted_purchases }),
            );
            done();
          },
          error: (err) => fail(err, 'purchases.deleteAllFailed'),
        });
        break;
    }
  }
}
