import { CommonModule } from '@angular/common';
import { Component, OnInit, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { ShoppingList } from '../../../models/shopping-list.model';
import { ShoppingListService } from '../../../services/shopping-list.service';
import { ToastService } from '../../../services/toast.service';
import { ModalComponent } from '../../shared/modal/modal.component';

@Component({
  selector: 'app-shopping-list-list',
  imports: [CommonModule, FormsModule, ModalComponent, TranslatePipe],
  templateUrl: './shopping-list-list.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './shopping-list-list.component.scss',
})
export class ShoppingListListComponent implements OnInit {
  shoppingLists: ShoppingList[] = [];
  loading = false;

  createOpen = false;
  createName = '';
  createDecklistText = '';
  creating = false;

  renameTarget: ShoppingList | null = null;
  renameValue = '';
  renaming = false;

  deleteTarget: ShoppingList | null = null;
  deleting = false;

  constructor(
    private readonly shoppingListService: ShoppingListService,
    private readonly toastService: ToastService,
    private readonly translate: TranslateService,
    private readonly router: Router,
  ) {}

  ngOnInit(): void {
    this.load();
  }

  load(): void {
    this.loading = true;
    this.shoppingListService.list().subscribe({
      next: (lists) => {
        this.shoppingLists = lists;
        this.loading = false;
      },
      error: () => {
        this.loading = false;
        this.toastService.show(this.translate.instant('shoppingLists.loadFailed'), 'error');
      },
    });
  }

  openCreate(): void {
    this.createName = '';
    this.createDecklistText = '';
    this.createOpen = true;
  }

  closeCreate(): void {
    if (!this.creating) {
      this.createOpen = false;
    }
  }

  submitCreate(): void {
    if (!this.createName.trim()) {
      this.toastService.show(this.translate.instant('shoppingLists.missingName'), 'error');
      return;
    }
    this.creating = true;
    this.shoppingListService.create(this.createName.trim(), this.createDecklistText).subscribe({
      next: (result) => {
        this.creating = false;
        this.createOpen = false;
        this.shoppingLists = [result.shopping_list, ...this.shoppingLists];
        this.toastService.show(this.translate.instant('shoppingLists.created'));
        if (result.lines_skipped > 0) {
          this.toastService.show(
            this.translate.instant('shoppingLists.linesSkipped', { count: result.lines_skipped }),
            'error',
          );
        }
        this.router.navigate(['/shopping-lists', result.shopping_list.id]);
      },
      error: (err) => {
        this.creating = false;
        this.toastService.show(
          err?.error?.detail ?? this.translate.instant('shoppingLists.createFailed'),
          'error',
        );
      },
    });
  }

  openList(shoppingList: ShoppingList): void {
    this.router.navigate(['/shopping-lists', shoppingList.id]);
  }

  openRename(shoppingList: ShoppingList, event: Event): void {
    event.stopPropagation();
    this.renameTarget = shoppingList;
    this.renameValue = shoppingList.name;
  }

  closeRename(): void {
    if (!this.renaming) {
      this.renameTarget = null;
    }
  }

  submitRename(): void {
    if (!this.renameTarget || !this.renameValue.trim()) {
      return;
    }
    this.renaming = true;
    this.shoppingListService.rename(this.renameTarget.id, this.renameValue.trim()).subscribe({
      next: (updated) => {
        this.renaming = false;
        this.shoppingLists = this.shoppingLists.map((sl) => (sl.id === updated.id ? updated : sl));
        this.toastService.show(this.translate.instant('shoppingLists.renamed'));
        this.renameTarget = null;
      },
      error: (err) => {
        this.renaming = false;
        this.toastService.show(
          err?.error?.detail ?? this.translate.instant('shoppingLists.renameFailed'),
          'error',
        );
      },
    });
  }

  openDeleteConfirm(shoppingList: ShoppingList, event: Event): void {
    event.stopPropagation();
    this.deleteTarget = shoppingList;
  }

  closeDeleteConfirm(): void {
    if (!this.deleting) {
      this.deleteTarget = null;
    }
  }

  confirmDelete(): void {
    if (!this.deleteTarget) {
      return;
    }
    const id = this.deleteTarget.id;
    this.deleting = true;
    this.shoppingListService.delete(id).subscribe({
      next: () => {
        this.deleting = false;
        this.shoppingLists = this.shoppingLists.filter((sl) => sl.id !== id);
        this.toastService.show(this.translate.instant('shoppingLists.deleted'));
        this.deleteTarget = null;
      },
      error: (err) => {
        this.deleting = false;
        this.toastService.show(
          err?.error?.detail ?? this.translate.instant('shoppingLists.deleteFailed'),
          'error',
        );
      },
    });
  }
}
