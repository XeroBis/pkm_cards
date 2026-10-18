
import { Component, OnInit, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { ShoppingListCard, ShoppingListDetail } from '../../../models/shopping-list.model';
import { CatalogService } from '../../../services/catalog.service';
import { ShoppingListService } from '../../../services/shopping-list.service';
import { ToastService } from '../../../services/toast.service';
import { ModalComponent } from '../../shared/modal/modal.component';

type CardFilter = 'all' | 'missing' | 'fully_got';
type SortDirection = 'asc' | 'desc';
type NameLanguage = 'en' | 'fr';

@Component({
  selector: 'app-shopping-list-detail',
  imports: [FormsModule, RouterModule, ModalComponent, TranslatePipe],
  templateUrl: './shopping-list-detail.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './shopping-list-detail.component.scss',
})
export class ShoppingListDetailComponent implements OnInit {
  shoppingList: ShoppingListDetail | null = null;
  loading = false;

  search = '';
  filter: CardFilter = 'all';
  sortDirection: SortDirection = 'asc';
  nameLanguage: NameLanguage = 'en';

  pasteOpen = false;
  pasteText = '';
  pasting = false;

  removeTarget: ShoppingListCard | null = null;
  removing = false;

  private shoppingListId!: number;

  constructor(
    private readonly route: ActivatedRoute,
    private readonly router: Router,
    private readonly shoppingListService: ShoppingListService,
    private readonly catalogService: CatalogService,
    private readonly toastService: ToastService,
    private readonly translate: TranslateService,
  ) {}

  ngOnInit(): void {
    this.nameLanguage = this.translate.currentLang() === 'fr' ? 'fr' : 'en';
    this.shoppingListId = Number(this.route.snapshot.paramMap.get('id'));
    this.load();
  }

  load(): void {
    this.loading = true;
    this.shoppingListService.get(this.shoppingListId).subscribe({
      next: (detail) => {
        this.shoppingList = detail;
        this.loading = false;
      },
      error: () => {
        this.loading = false;
        this.toastService.show(this.translate.instant('shoppingLists.detail.loadFailed'), 'error');
        this.router.navigate(['/shopping-lists']);
      },
    });
  }

  displayName(card: ShoppingListCard): string {
    return this.nameLanguage === 'fr' ? card.display_name : card.name;
  }

  imageUrl(card: ShoppingListCard): string {
    const path = this.nameLanguage === 'fr' && card.image_path_fr ? card.image_path_fr : card.image_path;
    return this.catalogService.thumbnailUrl(path);
  }

  get filteredCards(): ShoppingListCard[] {
    if (!this.shoppingList) {
      return [];
    }
    const term = this.search.trim().toLowerCase();
    let cards = this.shoppingList.cards;
    if (term) {
      cards = cards.filter((c) => this.displayName(c).toLowerCase().includes(term));
    }
    if (this.filter === 'missing') {
      cards = cards.filter((c) => c.quantity_owned < c.quantity_needed);
    } else if (this.filter === 'fully_got') {
      cards = cards.filter((c) => c.quantity_owned === c.quantity_needed);
    }
    return [...cards].sort((a, b) => {
      const cmp = this.displayName(a).localeCompare(this.displayName(b));
      return this.sortDirection === 'asc' ? cmp : -cmp;
    });
  }

  isFullyGot(card: ShoppingListCard): boolean {
    return card.quantity_owned === card.quantity_needed;
  }

  openPaste(): void {
    this.pasteText = '';
    this.pasteOpen = true;
  }

  closePaste(): void {
    if (!this.pasting) {
      this.pasteOpen = false;
    }
  }

  submitPaste(): void {
    if (!this.pasteText.trim()) {
      return;
    }
    this.pasting = true;
    this.shoppingListService.pasteMore(this.shoppingListId, this.pasteText).subscribe({
      next: (result) => {
        this.pasting = false;
        this.pasteOpen = false;
        this.shoppingList = result.shopping_list;
        this.toastService.show(
          this.translate.instant('shoppingLists.detail.pasteAdded', { count: result.lines_added }),
        );
        if (result.lines_skipped > 0) {
          this.toastService.show(
            this.translate.instant('shoppingLists.linesSkipped', { count: result.lines_skipped }),
            'error',
          );
        }
      },
      error: (err) => {
        this.pasting = false;
        this.toastService.show(
          err?.error?.detail ?? this.translate.instant('shoppingLists.detail.pasteFailed'),
          'error',
        );
      },
    });
  }

  changeQuantityOwned(card: ShoppingListCard, delta: number): void {
    const next = card.quantity_owned + delta;
    if (next < 0 || next > card.quantity_needed) {
      return;
    }
    const previous = card.quantity_owned;
    card.quantity_owned = next;
    this.shoppingListService.updateCardQuantity(this.shoppingListId, card.id, next).subscribe({
      error: (err) => {
        card.quantity_owned = previous;
        this.toastService.show(
          err?.error?.detail ?? this.translate.instant('shoppingLists.detail.quantityUpdateFailed'),
          'error',
        );
      },
    });
  }

  openRemoveConfirm(card: ShoppingListCard): void {
    this.removeTarget = card;
  }

  closeRemoveConfirm(): void {
    if (!this.removing) {
      this.removeTarget = null;
    }
  }

  confirmRemove(): void {
    if (!this.removeTarget || !this.shoppingList) {
      return;
    }
    const cardId = this.removeTarget.id;
    this.removing = true;
    this.shoppingListService.removeCard(this.shoppingListId, cardId).subscribe({
      next: () => {
        this.removing = false;
        if (this.shoppingList) {
          this.shoppingList.cards = this.shoppingList.cards.filter((c) => c.id !== cardId);
          this.shoppingList.total_cards = this.shoppingList.cards.length;
          this.shoppingList.fully_got_cards = this.shoppingList.cards.filter((c) =>
            this.isFullyGot(c),
          ).length;
        }
        this.toastService.show(this.translate.instant('shoppingLists.detail.removed'));
        this.removeTarget = null;
      },
      error: (err) => {
        this.removing = false;
        this.toastService.show(
          err?.error?.detail ?? this.translate.instant('shoppingLists.detail.removeCardFailed'),
          'error',
        );
      },
    });
  }
}
