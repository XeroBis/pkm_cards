import { CommonModule, isPlatformBrowser } from '@angular/common';
import { HttpEventType } from '@angular/common/http';
import { Component, Inject, OnDestroy, OnInit, PLATFORM_ID, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslateService } from '@ngx-translate/core';
import { EMPTY, Subscription, interval } from 'rxjs';
import { catchError, exhaustMap, switchMap, takeWhile } from 'rxjs/operators';

import { CardSet, CatalogStats, RefreshStepResult, RefreshStepStatus } from '../../models/card.model';
import { CatalogService, ImageArchiveSelection } from '../../services/catalog.service';
import { ToastService } from '../../services/toast.service';
import { UsersService } from '../../services/users.service';
import { downloadBlob } from '../../util/download';
import { GestionActionComponent } from '../shared/gestion-action/gestion-action.component';
import { GestionProgressComponent } from '../shared/gestion-progress/gestion-progress.component';

interface RefreshStepDef {
  key: string;
  title: string;
  description: string;
}

@Component({
  selector: 'app-catalog-management',
  imports: [CommonModule, FormsModule, GestionActionComponent, GestionProgressComponent],
  templateUrl: './catalog-management.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './catalog-management.component.scss',
})
export class CatalogManagementComponent implements OnInit, OnDestroy {
  // The refresh steps -- backend/routers/catalog.py's REFRESH_STEPS, run in
  // this order by "Run full refresh" too.
  readonly refreshSteps: RefreshStepDef[] = [
    {
      key: 'import_html',
      title: 'Import DATA/ HTML',
      description: 'Parse DATA/ set HTML into card_catalog rows (no network calls).',
    },
    {
      key: 'import_card_details',
      title: 'Import card details',
      description: 'Import cached TCGdex text in English and French for main sets. Promos and World Championships are skipped.',
    },
    {
      key: 'scrape_images',
      title: 'Scrape card images',
      description: 'Download every card scan (all variants/languages) missing from disk.',
    },
    {
      key: 'generate_thumbnails',
      title: 'Generate thumbnails',
      description: 'Generate any missing standard-scan thumbnails from downloaded card images.',
    },
    {
      key: 'scrape_logos_symbols',
      title: 'Scrape set logos & symbols',
      description: 'Download any missing set logo/symbol for the Sets page.',
    },
    {
      key: 'download_variant_icons',
      title: 'Download variant symbols',
      description: 'Download missing original Pokécardex variant badges from saved HTML sources.',
    },
    {
      key: 'update_embeddings',
      title: 'Update CLIP embeddings',
      description:
        'Compute a CLIP image embedding for any card missing one, for the Card Scan image-similarity match.',
    },
  ];

  isAdmin = false;
  stats: CatalogStats | null = null;

  collapsedSections: Record<'stats' | 'refresh' | 'images' | 'catalog', boolean> = {
    stats: false,
    refresh: false,
    images: false,
    catalog: false,
  };

  comboRunning = false;
  comboStatus: RefreshStepStatus | null = null;

  stepRunning: Record<string, boolean> = {};
  stepStatus: Record<string, RefreshStepStatus | null> = {};

  // One shared set of filters applies to image import and export.
  imageArchiveSelection: ImageArchiveSelection = {
    french: true,
    english: true,
    standard: true,
    variants: true,
    logos: true,
    symbols: true,
    setCodes: [],
  };
  imageArchiveSets: CardSet[] = [];
  importingImages = false;
  importUploadPercent = 0;
  imageImportStatus: RefreshStepStatus | null = null;
  exportingImages = false;
  exportingCatalog = false;
  importingCatalog = false;
  importingEmbeddings = false;
  exportingEmbeddings = false;

  private readonly isBrowser: boolean;
  private comboPollSubscription?: Subscription;
  private imageImportPollSubscription?: Subscription;
  private readonly stepPollSubscriptions: Record<string, Subscription> = {};

  constructor(
    private readonly catalogService: CatalogService,
    private readonly toastService: ToastService,
    private readonly translate: TranslateService,
    private readonly usersService: UsersService,
    @Inject(PLATFORM_ID) platformId: object,
  ) {
    this.isBrowser = isPlatformBrowser(platformId);
    for (const step of this.refreshSteps) {
      this.stepRunning[step.key] = false;
      this.stepStatus[step.key] = null;
    }
  }

  ngOnInit(): void {
    this.usersService.me().subscribe((user) => {
      this.isAdmin = user.is_admin;
      if (this.isBrowser && this.isAdmin) {
        this.loadStats();
        this.loadImageArchiveSets();
        this.resumeInProgressJobs();
      }
    });
  }

  ngOnDestroy(): void {
    this.comboPollSubscription?.unsubscribe();
    this.imageImportPollSubscription?.unsubscribe();
    for (const key of Object.keys(this.stepPollSubscriptions)) {
      this.stepPollSubscriptions[key]?.unsubscribe();
    }
  }

  toggleSection(key: 'stats' | 'refresh' | 'images' | 'catalog'): void {
    this.collapsedSections[key] = !this.collapsedSections[key];
  }

  private loadStats(): void {
    this.catalogService.getStats().subscribe((stats) => (this.stats = stats));
  }

  private loadImageArchiveSets(): void {
    this.catalogService.listSets().subscribe((sets) => {
      this.imageArchiveSets = sets;
      this.imageArchiveSelection.setCodes = sets.map((set) => set.set_code);
    });
  }

  /** Reattaches to any job still running server-side after a page reload --
   * otherwise a reload mid-job silently drops the progress bar even though
   * the backend job (and its in-memory status) keeps going. */
  private resumeInProgressJobs(): void {
    this.catalogService.refreshStatus().subscribe((status) => {
      if (status.status === 'running') {
        this.comboRunning = true;
        this.comboStatus = status;
        this.pollComboStatus();
      }
    });
    for (const step of this.refreshSteps) {
      this.catalogService.refreshStepStatus(step.key).subscribe((status) => {
        if (status.status === 'running') {
          this.stepRunning[step.key] = true;
          this.stepStatus[step.key] = status;
          this.pollStepStatus(step.key);
        }
      });
    }
  }

  /** Builds one toast message out of whichever result fields a step (or the
   * combo run) actually reported -- shared so every step's "done" toast
   * reads the same way as the old single refresh button's did. */
  private describeResult(result: RefreshStepResult): string {
    const parts: string[] = [];
    if (result.matched !== undefined) {
      parts.push(`Card details: ${result.matched} matched, ${result.unmatched ?? 0} unmatched, ${result.skipped ?? 0} skipped, ${result.failed ?? 0} failed, ${result.french_missing ?? 0} missing French`);
    }
    if (result.sets_processed || result.cards_upserted) {
      parts.push(
        this.translate.instant('browse.refreshAddedCards', {
          cards: result.cards_upserted ?? 0,
          sets: result.sets_processed ?? 0,
        }),
      );
    }
    if (result.images_downloaded) {
      parts.push(this.translate.instant('browse.refreshBackfilledImages', { count: result.images_downloaded }));
    }
    if (result.thumbnails_generated) {
      parts.push(`${result.thumbnails_generated} thumbnails generated`);
    }
    if (result.variants_added) {
      parts.push(this.translate.instant('browse.refreshVariantsAdded', { count: result.variants_added }));
    }
    if (result.set_logos_updated) {
      parts.push(
        this.translate.instant('browse.refreshSetLogosUpdated', {
          count: result.set_logos_updated,
        }),
      );
    }
    if (result.variant_icons_downloaded) {
      parts.push(`${result.variant_icons_downloaded} variant symbols downloaded`);
    }
    if (result.variant_icons_unavailable?.length) {
      parts.push(`Symbols unavailable (will retry): ${result.variant_icons_unavailable.join(", ")}`);
    }
    if (result.embeddings_added) {
      parts.push(this.translate.instant('browse.refreshEmbeddingsComputed', { count: result.embeddings_added }));
    }
    return parts.length ? `${parts.join(', ')}.` : this.translate.instant('browse.refreshNoChanges');
  }

  // ============ Run full refresh (combo) ============

  startFullRefresh(): void {
    if (this.comboRunning || this.anyStepRunning) {
      return;
    }
    this.comboRunning = true;
    this.comboStatus = null;
    this.catalogService.startRefresh().subscribe({
      next: () => this.pollComboStatus(),
      error: (err) => {
        if (err?.status === 409) {
          this.pollComboStatus();
          return;
        }
        this.comboRunning = false;
        this.toastService.show(this.translate.instant('browse.refreshStartFailed'), 'error');
      },
    });
  }

  private pollComboStatus(): void {
    this.comboPollSubscription?.unsubscribe();
    this.comboPollSubscription = interval(1000)
      .pipe(
        switchMap(() => this.catalogService.refreshStatus()),
        takeWhile((status) => status.status === 'running', true),
      )
      .subscribe({
        next: (status) => {
          this.comboStatus = status;
          if (status.status === 'done') {
            this.comboRunning = false;
            this.toastService.show(this.describeResult(status.result));
            this.loadStats();
          } else if (status.status === 'error') {
            this.comboRunning = false;
            this.toastService.show(status.error ?? this.translate.instant('browse.refreshFailed'), 'error');
          }
        },
        error: () => {
          this.comboRunning = false;
          this.toastService.show(this.translate.instant('browse.refreshLostConnection'), 'error');
        },
      });
  }

  get anyStepRunning(): boolean {
    return Object.values(this.stepRunning).some((running) => running);
  }

  get hasImageArchiveSelection(): boolean {
    const selection = this.imageArchiveSelection;
    return (selection.french || selection.english) && (selection.standard || selection.variants || selection.logos || selection.symbols) && selection.setCodes.length > 0;
  }

  isImageArchiveSetSelected(setCode: string): boolean {
    return this.imageArchiveSelection.setCodes.includes(setCode);
  }

  toggleImageArchiveSet(setCode: string, checked: boolean): void {
    this.imageArchiveSelection.setCodes = checked
      ? [...this.imageArchiveSelection.setCodes, setCode]
      : this.imageArchiveSelection.setCodes.filter((code) => code !== setCode);
  }

  setAllImageArchiveSets(checked: boolean): void {
    this.imageArchiveSelection.setCodes = checked ? this.imageArchiveSets.map((set) => set.set_code) : [];
  }

  // ============ Individual refresh steps ============

  startStep(key: string): void {
    if (this.stepRunning[key] || this.comboRunning) {
      return;
    }
    this.stepRunning[key] = true;
    this.stepStatus[key] = null;
    this.catalogService.startRefreshStep(key).subscribe({
      next: () => this.pollStepStatus(key),
      error: (err) => {
        if (err?.status === 409) {
          this.pollStepStatus(key);
          return;
        }
        this.stepRunning[key] = false;
        this.toastService.show(this.translate.instant('browse.refreshStartFailed'), 'error');
      },
    });
  }

  private pollStepStatus(key: string): void {
    this.stepPollSubscriptions[key]?.unsubscribe();
    this.stepPollSubscriptions[key] = interval(1000)
      .pipe(
        switchMap(() => this.catalogService.refreshStepStatus(key)),
        takeWhile((status) => status.status === 'running', true),
      )
      .subscribe({
        next: (status) => {
          this.stepStatus[key] = status;
          if (status.status === 'done') {
            this.stepRunning[key] = false;
            this.toastService.show(this.describeResult(status.result));
            this.loadStats();
          } else if (status.status === 'error') {
            this.stepRunning[key] = false;
            this.toastService.show(status.error ?? this.translate.instant('browse.refreshFailed'), 'error');
          }
        },
        error: () => {
          this.stepRunning[key] = false;
          this.toastService.show(this.translate.instant('browse.refreshLostConnection'), 'error');
        },
      });
  }

  // ============ Images ============
  // Both actions are synchronous; the selected filters are passed to the API.

  importImages(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) {
      return;
    }

    this.importingImages = true;
    this.importUploadPercent = 0;
    this.imageImportStatus = null;
    this.imageImportPollSubscription?.unsubscribe();
    this.imageImportPollSubscription = interval(500).pipe(
      exhaustMap(() => this.catalogService.imageImportStatus().pipe(
        catchError(() => EMPTY),
      )),
    ).subscribe((status) => {
      if (status.status === 'running') {
        this.imageImportStatus = status;
      }
    });
    this.catalogService.importImages(file, this.imageArchiveSelection).subscribe({
      next: (httpEvent) => {
        if (httpEvent.type === HttpEventType.UploadProgress && httpEvent.total) {
          this.importUploadPercent = Math.round((httpEvent.loaded / httpEvent.total) * 100);
        } else if (httpEvent.type === HttpEventType.Response) {
          this.imageImportPollSubscription?.unsubscribe();
          this.importingImages = false;
          this.toastService.show(this.translate.instant('browse.imagesImported'));
          this.loadStats();
          input.value = '';
        }
      },
      error: (err) => {
        this.imageImportPollSubscription?.unsubscribe();
        this.importingImages = false;
        this.toastService.show(err?.error?.detail ?? this.translate.instant('browse.imageImportFailed'), 'error');
        input.value = '';
      },
    });
  }

  exportImages(): void {
    this.exportingImages = true;
    this.catalogService.exportImages(this.imageArchiveSelection).subscribe({
      next: (blob) => {
        this.exportingImages = false;
        downloadBlob(blob, 'card_images.zip');
      },
      error: () => {
        this.exportingImages = false;
        this.toastService.show(this.translate.instant('browse.exportImagesFailed'), 'error');
      },
    });
  }

  // ============ Catalog export ============

  exportCatalog(): void {
    this.exportingCatalog = true;
    this.catalogService.exportCatalog().subscribe({
      next: (blob) => {
        this.exportingCatalog = false;
        downloadBlob(blob, 'cards_metadata.json');
      },
      error: () => {
        this.exportingCatalog = false;
        this.toastService.show(this.translate.instant('browse.exportCatalogFailed'), 'error');
      },
    });
  }

  importCatalog(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (!file || this.importingCatalog) return;
    this.importingCatalog = true;
    this.catalogService.importCatalog(file).subscribe({
      next: (result) => {
        this.importingCatalog = false;
        this.toastService.show(this.translate.instant('browse.catalogImported', result));
        this.loadStats();
        this.loadImageArchiveSets();
      },
      error: (error) => {
        this.importingCatalog = false;
        this.toastService.show(
          typeof error.error?.detail === 'string' ? error.error.detail : this.translate.instant('browse.importCatalogFailed'),
          'error',
        );
      },
    });
  }

  // ============ CLIP embeddings import/export (Images section) ============
  // Computing embeddings from scratch (CPU inference, ~170ms/image) lives
  // in the Refresh pipeline section as the update_embeddings step -- these
  // let a precomputed set be moved between instances instead, see
  // decisions.md's "Card Scan Recognition".

  importEmbeddings(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) {
      return;
    }

    this.importingEmbeddings = true;
    this.catalogService.importEmbeddings(file).subscribe({
      next: (result) => {
        this.importingEmbeddings = false;
        this.toastService.show(
          this.translate.instant('browse.embeddingsImported', {
            en: result.en_updated,
            fr: result.fr_updated,
          }),
        );
        input.value = '';
      },
      error: (err) => {
        this.importingEmbeddings = false;
        this.toastService.show(
          err?.error?.detail ?? this.translate.instant('browse.embeddingsImportFailed'),
          'error',
        );
        input.value = '';
      },
    });
  }

  exportEmbeddings(): void {
    this.exportingEmbeddings = true;
    this.catalogService.exportEmbeddings().subscribe({
      next: (blob) => {
        this.exportingEmbeddings = false;
        downloadBlob(blob, 'card_embeddings.npz');
      },
      error: () => {
        this.exportingEmbeddings = false;
        this.toastService.show(this.translate.instant('browse.exportEmbeddingsFailed'), 'error');
      },
    });
  }
}
