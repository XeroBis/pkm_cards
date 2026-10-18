import { CommonModule } from '@angular/common';
import {
  Component,
  ElementRef,
  EventEmitter,
  HostListener,
  Input,
  Output,
  ViewChild,
  ChangeDetectionStrategy
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subject } from 'rxjs';
import { debounceTime, distinctUntilChanged } from 'rxjs/operators';

import { DecklistConvertEntry } from '../../../models/card.model';
import { Deck, DeckCard, DeckDetail, DeckExportFormat, DeckExportMode, DeckHistoryEntry, DeckUpdate } from '../../../models/deck.model';
import { CatalogService } from '../../../services/catalog.service';
import { ConvertService } from '../../../services/convert.service';
import { DecksService } from '../../../services/decks.service';
import { ToastService } from '../../../services/toast.service';
import { downloadBlob } from '../../../util/download';
import { posterSlots } from '../../../util/deck-visuals';
import { CardDisplayNamePipe } from '../../../util/card-display-name.pipe';
import { DecklistPreviewComponent } from '../../shared/decklist-preview/decklist-preview.component';
import { ModalComponent } from '../../shared/modal/modal.component';

@Component({
  selector: 'app-deck-actions',
  imports: [CommonModule, FormsModule, ModalComponent, DecklistPreviewComponent, TranslatePipe, CardDisplayNamePipe],
  templateUrl: './deck-actions.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './deck-actions.component.scss',
})
export class DeckActionsComponent {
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

  @Input({ required: true }) deck!: Deck;

  @Output() renamed = new EventEmitter<Deck>();
  @Output() copied = new EventEmitter<Deck>();
  @Output() deleted = new EventEmitter<number>();
  @Output() pasted = new EventEmitter<DeckDetail>();

  exporting = false;
  exportOpen = false;
  exportMode: DeckExportMode = 'full';

  menuOpen = false;

  copyOpen = false;
  copyName = '';
  copyLoading = false;

  renameOpen = false;
  renameName = '';
  renameLoading = false;

  /** Up to 3 slots, `null` for an unpicked one -- edited alongside the name
   * in the same "Rename deck" modal, see documentation/features.md's
   * "Poster cards". */
  posterSelection: (DeckCard | null)[] = [null, null, null];
  posterCardChoices: DeckCard[] = [];
  posterCardChoicesLoading = false;
  posterPickerSlot: number | null = null;

  deleteConfirmOpen = false;
  deleteLoading = false;

  historyOpen = false;
  historyItems: DeckHistoryEntry[] = [];
  historyTotal = 0;
  historyPage = 1;
  historyLoading = false;
  historyLoadingMore = false;
  private historyObserver?: IntersectionObserver;

  pasteOpen = false;
  pasteText = '';
  pastePreviewEntries: DecklistConvertEntry[] = [];
  pastePreviewLoading = false;
  pasteSubmitting = false;
  private readonly pasteTextChanged = new Subject<string>();

  constructor(
    private readonly decksService: DecksService,
    private readonly catalogService: CatalogService,
    private readonly convertService: ConvertService,
    private readonly toastService: ToastService,
    private readonly elementRef: ElementRef<HTMLElement>,
    private readonly translate: TranslateService,
  ) {
    this.pasteTextChanged.pipe(debounceTime(400), distinctUntilChanged()).subscribe((text) => {
      this.previewPaste(text);
    });
  }

  toggleMenu(): void {
    this.menuOpen = !this.menuOpen;
  }

  closeMenu(): void {
    this.menuOpen = false;
  }

  @HostListener('document:click', ['$event'])
  onDocumentClick(event: MouseEvent): void {
    if (this.menuOpen && !this.elementRef.nativeElement.contains(event.target as Node)) {
      this.menuOpen = false;
    }
  }

  /** Opens the export modal: a JSON/TCGPlayer/Cardmarket format picker,
   * plus -- for a phantom deck only -- the full/missing/not-available
   * want-list mode picker, since its export can be filtered down to just
   * what's missing. Normal decks always use "full" (their only meaningful
   * mode -- everything they hold is already fully owned). */
  exportDeck(): void {
    this.exportMode = 'full';
    this.exportOpen = true;
  }

  closeExport(): void {
    if (!this.exporting) {
      this.exportOpen = false;
    }
  }

  /** JSON downloads a file; TCGPlayer/Cardmarket fetch the same
   * Decklist-Converter-formatted text the backend renders and copy it to
   * the clipboard instead. */
  doExport(format: DeckExportFormat): void {
    this.exporting = true;
    if (format === 'json') {
      this.decksService.exportDeck(this.deck.id, this.exportMode).subscribe({
        next: (data) => {
          this.exporting = false;
          this.exportOpen = false;
          const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
          downloadBlob(blob, `${this.deck.name}.json`);
        },
        error: () => {
          this.exporting = false;
          this.toastService.show(this.translate.instant('decks.exportDeckFailed'), 'error');
        },
      });
      return;
    }
    this.decksService.exportDeckText(this.deck.id, format, this.exportMode).subscribe({
      next: (text) => {
        this.exporting = false;
        this.exportOpen = false;
        this.copyToClipboard(text);
      },
      error: () => {
        this.exporting = false;
        this.toastService.show(this.translate.instant('decks.exportDeckFailed'), 'error');
      },
    });
  }

  private copyToClipboard(text: string): void {
    navigator.clipboard.writeText(text).then(
      () => this.toastService.show(this.translate.instant('decks.exportCopied')),
      () => this.toastService.show(this.translate.instant('decks.exportCopyFailed'), 'error'),
    );
  }

  openCopy(): void {
    this.copyName = this.translate.instant('decks.copyOfName', { name: this.deck.name });
    this.copyOpen = true;
  }

  closeCopy(): void {
    this.copyOpen = false;
  }

  submitCopy(): void {
    if (!this.copyName.trim()) {
      return;
    }
    this.copyLoading = true;
    this.decksService.copy(this.deck.id, { name: this.copyName.trim() }).subscribe({
      next: (deck) => {
        this.copyLoading = false;
        this.copyOpen = false;
        this.toastService.show(this.translate.instant('decks.copiedDeck', { name: deck.name }));
        this.copied.emit(deck);
      },
      error: (err) => {
        this.copyLoading = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('decks.copyDeckFailed'), 'error');
      },
    });
  }

  openPaste(): void {
    this.pasteText = '';
    this.pastePreviewEntries = [];
    this.pasteOpen = true;
  }

  closePaste(): void {
    this.pasteOpen = false;
  }

  onPasteTextChange(): void {
    this.pasteTextChanged.next(this.pasteText);
  }

  private previewPaste(text: string): void {
    if (!text.trim()) {
      this.pastePreviewEntries = [];
      this.pastePreviewLoading = false;
      return;
    }
    this.pastePreviewLoading = true;
    this.convertService.convertDecklist(text).subscribe({
      next: (res) => {
        this.pastePreviewEntries = res.entries;
        this.pastePreviewLoading = false;
      },
      error: () => {
        this.pastePreviewLoading = false;
      },
    });
  }

  submitPaste(): void {
    if (!this.pasteText.trim()) {
      return;
    }
    this.pasteSubmitting = true;
    this.decksService.addFromPaste(this.deck.id, { decklist_text: this.pasteText }).subscribe({
      next: (deck) => {
        this.pasteSubmitting = false;
        this.pasteOpen = false;
        this.pasteText = '';
        this.pastePreviewEntries = [];
        this.toastService.show(this.translate.instant('decks.pasteAddedToDeck'));
        this.pasted.emit(deck);
      },
      error: (err) => {
        this.pasteSubmitting = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('decks.pasteAddFailed'), 'error');
      },
    });
  }

  openRename(): void {
    this.renameName = this.deck.name;
    this.posterSelection = posterSlots(this.deck.poster_cards);
    this.posterPickerSlot = null;
    this.renameOpen = true;
    this.posterCardChoicesLoading = true;
    this.decksService.get(this.deck.id).subscribe({
      next: (detail) => {
        this.posterCardChoices = detail.cards;
        this.posterCardChoicesLoading = false;
      },
      error: () => {
        this.posterCardChoicesLoading = false;
      },
    });
  }

  closeRename(): void {
    this.renameOpen = false;
    this.posterPickerSlot = null;
  }

  thumbnailUrl(imagePath: string): string {
    return this.catalogService.thumbnailUrl(imagePath);
  }

  /** Every deck card not already occupying a different poster slot -- so
   * the same card can't be picked twice, but re-opening the picker on an
   * already-filled slot still offers to swap it for another. */
  posterChoicesFor(slot: number): DeckCard[] {
    const takenElsewhere = new Set(
      this.posterSelection.filter((_, i) => i !== slot).map((c) => c?.id),
    );
    return this.posterCardChoices.filter((c) => !takenElsewhere.has(c.id));
  }

  openPosterPicker(slot: number): void {
    this.posterPickerSlot = slot;
  }

  closePosterPicker(): void {
    this.posterPickerSlot = null;
  }

  choosePosterCard(slot: number, card: DeckCard): void {
    this.posterSelection = this.posterSelection.map((c, i) => (i === slot ? card : c));
    this.posterPickerSlot = null;
  }

  clearPosterSlot(slot: number): void {
    this.posterSelection = this.posterSelection.map((c, i) => (i === slot ? null : c));
  }

  submitRename(): void {
    const name = this.renameName.trim();
    if (!name) {
      return;
    }
    const payload: DeckUpdate = {
      poster_card_ids: this.posterSelection.filter((c): c is DeckCard => c !== null).map((c) => c.id),
    };
    const nameChanged = name !== this.deck.name;
    if (nameChanged) {
      payload.name = name;
    }
    this.renameLoading = true;
    this.decksService.update(this.deck.id, payload).subscribe({
      next: (deck) => {
        this.renameLoading = false;
        this.renameOpen = false;
        if (nameChanged) {
          this.toastService.show(this.translate.instant('decks.renamedDeck', { name: deck.name }));
        }
        this.renamed.emit(deck);
      },
      error: (err) => {
        this.renameLoading = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('decks.renameDeckFailed'), 'error');
      },
    });
  }

  openDeleteConfirm(): void {
    this.deleteConfirmOpen = true;
  }

  closeDeleteConfirm(): void {
    this.deleteConfirmOpen = false;
  }

  confirmDelete(): void {
    this.deleteLoading = true;
    this.decksService.delete(this.deck.id).subscribe({
      next: () => {
        this.deleteLoading = false;
        this.deleteConfirmOpen = false;
        this.toastService.show(this.translate.instant('decks.deletedDeck', { name: this.deck.name }));
        this.deleted.emit(this.deck.id);
      },
      error: (err) => {
        this.deleteLoading = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('decks.deleteDeckFailed'), 'error');
      },
    });
  }

  openHistory(): void {
    this.historyOpen = true;
    this.historyItems = [];
    this.historyPage = 1;
    this.historyTotal = 0;
    this.loadHistoryPage(1);
  }

  closeHistory(): void {
    this.historyOpen = false;
    this.historyObserver?.disconnect();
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
    this.decksService.history(this.deck.id, page).subscribe({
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
        this.toastService.show(this.translate.instant('decks.loadHistoryFailed'), 'error');
      },
    });
  }

  historyLabel(entry: DeckHistoryEntry): string {
    switch (entry.action) {
      case 'created':
        return this.translate.instant('decks.historyCreated', { name: entry.detail });
      case 'renamed':
        return this.translate.instant('decks.historyRenamed', {
          oldName: entry.old_value,
          newName: entry.new_value,
        });
      case 'description_changed':
        return this.translate.instant('decks.historyDescriptionChanged');
      case 'copied':
        return entry.detail ?? this.translate.instant('decks.historyCopied');
      case 'card_added':
        return this.translate.instant('decks.historyCardAdded', {
          quantity: entry.new_value,
          name: entry.detail,
        });
      case 'card_quantity_changed':
        return this.translate.instant('decks.historyCardQuantityChanged', {
          name: entry.detail,
          oldValue: entry.old_value,
          newValue: entry.new_value,
        });
      case 'card_removed':
        return this.translate.instant('decks.historyCardRemoved', {
          name: entry.detail,
          oldValue: entry.old_value,
        });
    }
  }
}
