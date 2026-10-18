import { Routes } from '@angular/router';

import { authGuard } from './auth/auth.guard';
import { BrowseComponent } from './components/browse/browse.component';
import { CatalogManagementComponent } from './components/catalog-management/catalog-management.component';
import { CollectionComponent } from './components/collection/collection.component';
import { MissingIntervalsComponent } from './components/missing-intervals/missing-intervals.component';
import { CombatsComponent } from './components/combats/combats.component';
import { ConvertComponent } from './components/convert/convert.component';
import { DeckDetailComponent } from './components/deck/deck-detail/deck-detail.component';
import { DeckListComponent } from './components/deck/deck-list/deck-list.component';
import { DesignComponent } from './components/design/design.component';
import { GestionComponent } from './components/gestion/gestion.component';
import { PurchasesComponent } from './components/purchases/purchases.component';
import { ScanComponent } from './components/scan/scan.component';
import { SetDetailComponent } from './components/sets/set-detail/set-detail.component';
import { SetsListComponent } from './components/sets/sets-list/sets-list.component';
import { SharedSetComponent } from './components/sets/shared-set/shared-set.component';
import { ShoppingListDetailComponent } from './components/shopping-lists/shopping-list-detail/shopping-list-detail.component';
import { ShoppingListListComponent } from './components/shopping-lists/shopping-list-list/shopping-list-list.component';

export const routes: Routes = [
  // Deliberately outside the authGuard-wrapped block below -- the one
  // public route in the app, see documentation/architecture.md's "One
  // deliberate public exception".
  { path: 'shared/:token', component: SharedSetComponent },
  {
    path: '',
    canActivate: [authGuard],
    children: [
      { path: '', pathMatch: 'full', redirectTo: 'browse' },
      { path: 'browse', component: BrowseComponent },
      { path: 'sets', component: SetsListComponent },
      { path: 'sets/:setCode', component: SetDetailComponent },
      { path: 'collection', component: CollectionComponent },
      // Compact per-set card-number ranges for in-store bulk checks.
      { path: 'missing', component: MissingIntervalsComponent },
      { path: 'decks', component: DeckListComponent },
      { path: 'decks/:id', component: DeckDetailComponent },
      { path: 'combats', component: CombatsComponent },
      { path: 'purchases', component: PurchasesComponent },
      { path: 'shopping-lists', component: ShoppingListListComponent },
      { path: 'shopping-lists/:id', component: ShoppingListDetailComponent },
      { path: 'convert', component: ConvertComponent },
      { path: 'scan', component: ScanComponent },
      { path: 'gestion', component: GestionComponent },
      { path: 'catalog-management', component: CatalogManagementComponent },
      { path: 'design', component: DesignComponent },
    ],
  },
  { path: '**', redirectTo: 'browse' },
];
