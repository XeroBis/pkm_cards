import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { ActivatedRoute } from '@angular/router';

import { SharedSetComponent } from '../shared-set/shared-set.component';
import { PublicSharesService } from '../../../services/shares.service';
import { SharedSet, SharedSetCard } from '../../../models/card.model';
import { Card, CardCatalogEntry } from '../../../models/card.model';
import { SetDetailComponent } from './set-detail.component';

describe('Set detail Standard completion', () => {
  it('requires Standard copies even when other prints are owned', () => {
    TestBed.configureTestingModule({
      imports: [SetDetailComponent],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideTranslateService({}),
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: { get: () => 'CRI' } } } },
      ],
    });
    const component = TestBed.createComponent(SetDetailComponent).componentInstance;
    component.onVariantsChange(['standard']);
    const entry = { id: 1 } as CardCatalogEntry;
    const owned = {
      quantity: 2, allocated: 0,
      variants: [{ variant_type: 'reverse', quantity: 2 }],
    } as Card;
    component.ownedCards.set(entry.id, owned);
    component.filteredCards = [entry];
    expect(component.quantityOwned(entry)).toBe(0);
    expect(component.displayedCompletionPercent).toBe(0);

    owned.variants.push({ variant_type: 'standard', quantity: 1, image_path_fr: null, image_path_us: null });
    expect(component.quantityOwned(entry)).toBe(1);
    expect(component.displayedCompletionPercent).toBe(100);
  });

  it('applies deck exclusion to selected print variants when filtering missing cards', () => {
    TestBed.configureTestingModule({
      imports: [SetDetailComponent],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideTranslateService({}),
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: { get: () => 'CRI' } } } },
      ],
    });
    const component = TestBed.createComponent(SetDetailComponent).componentInstance;
    const entry = {
      id: 1, name: 'Pikachu', card_number: '1', rarity: 'Common',
      variants: [{ variant_type: 'standard' }, { variant_type: 'reverse' }],
    } as CardCatalogEntry;
    component.cards = [entry];
    component.ownedCards.set(entry.id, {
      allocated: 1,
      allocated_variants: { reverse: 1 },
      variants: [
        { variant_type: 'standard', quantity: 2 },
        { variant_type: 'reverse', quantity: 1 },
      ],
    } as Card);

    component.onVariantsChange(['standard', 'reverse']);
    component.toggleMissingOnly();
    expect(component.filteredCards).toHaveLength(0);

    component.toggleExcludeInDeck();
    expect(component.displayedVariants(entry).map(v => v.variant_type)).toEqual(['reverse']);
    expect(component.variantTileOwnedQuantity(entry, entry.variants[0])).toBe(2);
    expect(component.variantTileOwnedQuantity(entry, entry.variants[1])).toBe(0);
    expect(component.reverseQuantity(entry)).toBe(0);
    expect(component.filteredCards).toEqual([entry]);
    expect(component.displayedCount).toBe(1);
    expect(component.displayedCompletionPercent).toBe(0);

    component.toggleMissingOnly();
    component.toggleDuplicatesOnly();
    expect(component.displayedVariants(entry).map(v => v.variant_type)).toEqual(['standard']);
  });

  it('keeps Reverse visible when only Standard copies are allocated to a deck', () => {
    TestBed.configureTestingModule({
      imports: [SetDetailComponent],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideTranslateService({}),
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: { get: () => 'CRI' } } } },
      ],
    });
    const component = TestBed.createComponent(SetDetailComponent).componentInstance;
    const entry = {
      id: 1, name: 'Pikachu', card_number: '1', rarity: 'Common',
      variants: [{ variant_type: 'standard' }, { variant_type: 'reverse' }],
    } as CardCatalogEntry;
    component.cards = [entry];
    component.ownedCards.set(entry.id, {
      allocated: 4,
      allocated_variants: { standard: 4 },
      variants: [
        { variant_type: 'standard', quantity: 4 },
        { variant_type: 'reverse', quantity: 1 },
      ],
    } as Card);

    expect(component.reverseQuantity(entry)).toBe(1);
    component.toggleExcludeInDeck();
    expect(component.quantityOwned(entry)).toBe(0);
    expect(component.reverseQuantity(entry)).toBe(1);
    component.onVariantsChange(['standard', 'reverse']);
    expect(component.variantTileOwnedQuantity(entry, entry.variants[1])).toBe(1);
    component.toggleMissingOnly();
    expect(component.displayedVariants(entry).map(v => v.variant_type)).toEqual(['standard']);
  });
});


describe('Shared set print filtering', () => {
  it('matches exact Standard ownership and multi-print counts in grid and checklist', () => {
    const component = new SharedSetComponent(
      {} as ActivatedRoute, {} as PublicSharesService,
    );
    component.onVariantsChange(['standard']);
    const card = {
      id: 1, name: 'Pikachu', card_number: '1', rarity: 'Common', quantity_owned: 2,
      print_variants: [{ variant_type: 'standard' }, { variant_type: 'reverse' }],
      variants: [{ variant_type: 'reverse', quantity: 2 }],
    } as SharedSetCard;
    component.set = { cards: [card] } as SharedSet;
    expect(component.displayedCount).toBe(1);
    expect(component.displayedCompletionPercent).toBe(0);
    component.missingOnly = true;
    expect(component.filteredCards).toHaveLength(1);
    component.onVariantsChange(['standard', 'reverse']);
    expect(component.filteredCards).toHaveLength(1);
    expect(component.displayedVariants(card).map(v => v.variant_type)).toEqual(['standard']);
    expect(component.displayedCount).toBe(1);
    component.view = 'checklist';
    expect(component.displayedVariants(card).map(v => v.variant_type)).toEqual(['standard']);
    component.missingOnly = false;
    expect(component.displayedCount).toBe(2);
    expect(component.displayedCompletionPercent).toBe(50);
    component.missingOnly = true;
    component.onVariantsChange(['reverse']);
    expect(component.filteredCards).toHaveLength(0);
    component.missingOnly = false;
    component.view = 'checklist';
    expect(component.displayedCount).toBe(1);
    expect(component.displayedCompletionPercent).toBe(100);
    component.onVariantsChange([]);
    component.duplicatesOnly = true;
    expect(component.displayedVariants(card).map(v => v.variant_type)).toEqual(['reverse']);
  });
});
