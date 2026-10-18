
import { Component, OnInit, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { forkJoin, of, Subject } from 'rxjs';
import { catchError, debounceTime, distinctUntilChanged, map } from 'rxjs/operators';

import { DecklistConvertEntry } from '../../../models/card.model';
import { Deck, DeckType } from '../../../models/deck.model';
import { CatalogService } from '../../../services/catalog.service';
import { ConvertService } from '../../../services/convert.service';
import { DecksService } from '../../../services/decks.service';
import { ToastService } from '../../../services/toast.service';
import { CardDisplayNamePipe } from '../../../util/card-display-name.pipe';
import {
  computeEnergyBadges,
  energyIconUrl as toEnergyIconUrl,
  EnergyBadge,
  posterSlots,
} from '../../../util/deck-visuals';
import { DecklistPreviewComponent } from '../../shared/decklist-preview/decklist-preview.component';
import { ModalComponent } from '../../shared/modal/modal.component';
import { DeckActionsComponent } from '../deck-actions/deck-actions.component';
import { MultiDraftExportComponent } from '../multi-draft-export/multi-draft-export.component';

interface DeckVisuals {
  energyBadges: EnergyBadge[];
}

@Component({
  selector: 'app-deck-list',
  imports: [
    FormsModule,
    RouterLink,
    DeckActionsComponent,
    ModalComponent,
    DecklistPreviewComponent,
    MultiDraftExportComponent,
    TranslatePipe,
    CardDisplayNamePipe
],
  templateUrl: './deck-list.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './deck-list.component.scss',
})
export class DeckListComponent implements OnInit {
  decks: Deck[] = [];
  loading = false;
  visualsLoaded = false;
  search = '';
  deckVisuals: Record<number, DeckVisuals> = {};

  createDeckOpen = false;
  createDeckLoading = false;
  newDeckName = '';
  newDeckDescription = '';
  newDeckType: DeckType = 'normal';
  newDeckDecklistText = '';
  decklistPreviewEntries: DecklistConvertEntry[] = [];
  decklistPreviewLoading = false;
  decklistOpen = false;

  private readonly decklistTextChanged = new Subject<string>();

  constructor(
    private readonly decksService: DecksService,
    private readonly catalogService: CatalogService,
    private readonly convertService: ConvertService,
    private readonly toastService: ToastService,
    private readonly translate: TranslateService,
    private readonly router: Router,
  ) {
    this.decklistTextChanged.pipe(debounceTime(400), distinctUntilChanged()).subscribe((text) => {
      this.previewDecklist(text);
    });
  }

  ngOnInit(): void {
    this.load();
  }

  openDeck(deckId: number): void {
    this.router.navigate(['/decks', deckId]);
  }

  load(): void {
    this.loading = true;
    this.visualsLoaded = false;
    this.decksService.list().subscribe({
      next: (decks) => {
        this.decks = decks;
        this.loading = false;
        this.loadVisuals(decks);
      },
      error: () => (this.loading = false),
    });
  }

  get filteredDecks(): Deck[] {
    const term = this.search.trim().toLowerCase();
    if (!term) {
      return this.decks;
    }
    return this.decks.filter((d) => d.name.toLowerCase().includes(term));
  }

  private loadVisuals(decks: Deck[]): void {
    if (decks.length === 0) {
      this.visualsLoaded = true;
      return;
    }
    forkJoin(
      decks.map((deck) =>
        this.decksService.get(deck.id).pipe(
          map((detail) => ({
            id: deck.id,
            energyBadges: computeEnergyBadges(detail.cards),
          })),
          catchError(() => of(null)),
        ),
      ),
    ).subscribe((results) => {
      const visuals: Record<number, DeckVisuals> = {};
      for (const result of results) {
        if (result) {
          visuals[result.id] = { energyBadges: result.energyBadges };
        }
      }
      this.deckVisuals = visuals;
      this.visualsLoaded = true;
    });
  }

  visualsFor(deckId: number): DeckVisuals {
    return this.deckVisuals[deckId] ?? { energyBadges: [] };
  }

  imageUrl(imagePath: string): string {
    return this.catalogService.thumbnailUrl(imagePath);
  }

  posterSlots(deck: Deck) {
    return posterSlots(deck.poster_cards);
  }

  energyIconUrl(icon: string): string {
    return toEnergyIconUrl(icon);
  }

  openCreateDeck(): void {
    this.newDeckName = '';
    this.newDeckDescription = '';
    this.newDeckType = 'normal';
    this.newDeckDecklistText = '';
    this.decklistPreviewEntries = [];
    this.decklistOpen = false;
    this.createDeckOpen = true;
  }

  closeCreateDeck(): void {
    if (!this.createDeckLoading) {
      this.createDeckOpen = false;
    }
  }

  toggleDecklist(): void {
    this.decklistOpen = !this.decklistOpen;
  }

  onDecklistTextChange(): void {
    this.decklistTextChanged.next(this.newDeckDecklistText);
  }

  private previewDecklist(text: string): void {
    if (!text.trim()) {
      this.decklistPreviewEntries = [];
      this.decklistPreviewLoading = false;
      return;
    }
    this.decklistPreviewLoading = true;
    this.convertService.convertDecklist(text).subscribe({
      next: (res) => {
        this.decklistPreviewEntries = res.entries;
        this.decklistPreviewLoading = false;
      },
      error: () => {
        this.decklistPreviewLoading = false;
      },
    });
  }

  createDeck(): void {
    if (!this.newDeckName.trim()) {
      return;
    }
    this.createDeckLoading = true;
    this.decksService
      .create({
        name: this.newDeckName.trim(),
        description: this.newDeckDescription || null,
        deck_type: this.newDeckType,
        decklist_text: this.newDeckDecklistText.trim() || null,
      })
      .subscribe({
        next: (deck) => {
          this.createDeckLoading = false;
          this.createDeckOpen = false;
          this.decks.push(deck);
          this.toastService.show(this.translate.instant('decks.createdDeck', { name: deck.name }));
        },
        error: (err) => {
          this.createDeckLoading = false;
          this.toastService.show(err?.error?.detail ?? this.translate.instant('decks.createDeckFailed'), 'error');
        },
      });
  }

  onDeleted(deckId: number): void {
    this.decks = this.decks.filter((d) => d.id !== deckId);
  }

  onRenamed(deck: Deck): void {
    const index = this.decks.findIndex((d) => d.id === deck.id);
    if (index !== -1) {
      this.decks[index] = { ...this.decks[index], name: deck.name, poster_cards: deck.poster_cards };
    }
  }

  onCopied(deck: Deck): void {
    this.decks.push(deck);
    this.decksService.get(deck.id).subscribe((detail) => {
      this.deckVisuals = {
        ...this.deckVisuals,
        [deck.id]: { energyBadges: computeEnergyBadges(detail.cards) },
      };
    });
  }
}
