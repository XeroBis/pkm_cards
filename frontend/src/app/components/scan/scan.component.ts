
import { AfterViewInit, Component, ElementRef, OnDestroy, ViewChild, ChangeDetectionStrategy } from '@angular/core';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { ScanCandidate, ScanResult, VARIANT_LABELS, VariantType } from '../../models/card.model';
import { CatalogService } from '../../services/catalog.service';
import { ScanService } from '../../services/scan.service';
import { CardDisplayNamePipe } from '../../util/card-display-name.pipe';

// How long a *match* result stays on screen before the camera preview
// resumes. A no-match hint has no such delay -- see onMiss() -- it clears
// as soon as the next auto-scan attempt fires.
const RESULT_DISPLAY_MS = 1500;
// How often an automatic capture is attempted while the camera is live and
// not paused on a result -- see startAutoScan().
const AUTO_SCAN_INTERVAL_MS = 500;
// How many recent matches the "last scanned" list keeps, most recent first.
const RECENT_SCANS_LIMIT = 10;
// A physical card is 63mm x 88mm, so its short/long side ratio is ~0.716.
// Must match backend/routers/scan.py's CARD_ASPECT_RATIO fallback exactly
// in spirit (the backend no longer hardcodes a box -- see below -- but its
// own fallback for a request missing box fields uses this same ratio).
const CARD_ASPECT_RATIO = 63 / 88;
// The guide box never exceeds this fraction of the camera frame's width or
// height, whichever is more restrictive -- see computeGuideBox(). A
// landscape webcam and a portrait phone need very different box shapes to
// both fit and look reasonably sized, which a single fixed-width-percent
// box (the original design) can't do -- on a landscape frame, a box 70%
// of the *width* at the card's portrait ratio is taller than the entire
// frame.
const MAX_BOX_FRACTION = 0.8;

interface GuideBox {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

@Component({
  selector: 'app-scan',
  imports: [TranslatePipe, CardDisplayNamePipe],
  templateUrl: './scan.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './scan.component.scss',
})
export class ScanComponent implements AfterViewInit, OnDestroy {
  @ViewChild('video') videoRef!: ElementRef<HTMLVideoElement>;
  @ViewChild('canvas') canvasRef!: ElementRef<HTMLCanvasElement>;

  cameraError = false;
  result: ScanResult | null = null;
  noMatch = false;
  // Populated instead of noMatch when the backend found no confident match
  // but at least one candidate cleared its lower similarity bar -- see
  // selectCandidate()/dismissCandidates() and documentation/decisions.md's
  // "Card Scan Recognition". Auto-scan stays paused while this is shown.
  candidates: ScanCandidate[] = [];
  recentScans: ScanResult[] = [];
  // Which language's embedding index to match against (see scan.service.ts,
  // backend/routers/scan.py) -- defaults to the account's language
  // preference, same pattern as shopping-list-detail's own EN/FR toggle,
  // but not persisted: it just resets to the account default each visit.
  scanLanguage: 'en' | 'fr' = 'en';
  // Set once, from the camera stream's own dimensions (varies by device --
  // a landscape webcam vs. a portrait phone) -- see scan.component.scss's
  // .scan-viewport. Needed so the CSS aspect-ratio (and therefore the
  // guide box, sized/positioned from the same frame-pixel math as
  // guideBox below) lines up with the actual video stream.
  videoAspectRatio: number | null = null;
  // The guide box's own on-screen position, as CSS percentages of the
  // viewport -- computed once alongside guideBoxPixels below (same
  // source numbers, different units) rather than read back from the DOM,
  // since the viewport's aspect-ratio is kept equal to the video's own
  // (see videoAspectRatio), so frame-pixel percentages and viewport-CSS
  // percentages are the same numbers.
  guideBoxStyle: { left: string; top: string; width: string; height: string } | null = null;

  private stream: MediaStream | null = null;
  private resultTimer: ReturnType<typeof setTimeout> | null = null;
  private autoScanTimer: ReturnType<typeof setInterval> | null = null;
  private identifying = false;
  private paused = false;
  // The same guide box as guideBoxStyle, in the camera frame's own pixel
  // coordinates -- sent to the backend with every /api/scan/identify
  // request so it crops exactly what's drawn on screen, rather than the
  // backend assuming a fixed fraction that can't be right for every
  // camera aspect ratio at once (see backend/routers/scan.py's docstring).
  private guideBoxPixels: GuideBox | null = null;

  constructor(
    private readonly scanService: ScanService,
    private readonly catalogService: CatalogService,
    private readonly translate: TranslateService,
  ) {
    this.scanLanguage = this.translate.currentLang() === 'fr' ? 'fr' : 'en';
  }

  async ngAfterViewInit(): Promise<void> {
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: 'environment',
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
      });
      this.videoRef.nativeElement.srcObject = this.stream;
      await this.videoRef.nativeElement.play();
      const video = this.videoRef.nativeElement;
      this.videoAspectRatio = video.videoWidth / video.videoHeight;
      this.guideBoxPixels = this.computeGuideBox(video.videoWidth, video.videoHeight);
      this.guideBoxStyle = {
        left: `${(100 * this.guideBoxPixels.left) / video.videoWidth}%`,
        top: `${(100 * this.guideBoxPixels.top) / video.videoHeight}%`,
        width: `${(100 * (this.guideBoxPixels.right - this.guideBoxPixels.left)) / video.videoWidth}%`,
        height: `${(100 * (this.guideBoxPixels.bottom - this.guideBoxPixels.top)) / video.videoHeight}%`,
      };
      this.startAutoScan();
    } catch (error) {
      console.error('[Card Scan] Failed to start camera:', error);
      this.cameraError = true;
    }
  }

  ngOnDestroy(): void {
    if (this.resultTimer) {
      clearTimeout(this.resultTimer);
    }
    if (this.autoScanTimer) {
      clearInterval(this.autoScanTimer);
    }
    this.stream?.getTracks().forEach((track) => track.stop());
  }

  thumbnailUrl(imagePath: string): string {
    return this.catalogService.thumbnailUrl(imagePath);
  }

  variantLabel(variantType: VariantType): string {
    return VARIANT_LABELS[variantType];
  }

  setScanLanguage(language: 'en' | 'fr'): void {
    this.scanLanguage = language;
  }

  private startAutoScan(): void {
    this.autoScanTimer = setInterval(() => this.attemptCapture(), AUTO_SCAN_INTERVAL_MS);
  }

  private attemptCapture(): void {
    if (this.identifying || this.paused) {
      return;
    }
    this.noMatch = false;
    this.captureFrame().then((blob) => {
      if (blob) {
        this.identify(blob);
      }
    });
  }

  /** The largest CARD_ASPECT_RATIO-shaped box, centered, that fits within
   * MAX_BOX_FRACTION of *both* the frame's width and height -- tries
   * sizing from the width first, and falls back to sizing from the
   * height if that would overflow (the case a landscape camera frame
   * hits: a box 80% of the width, at a portrait card ratio, would be
   * taller than the whole frame). */
  private computeGuideBox(frameWidth: number, frameHeight: number): GuideBox {
    let width = frameWidth * MAX_BOX_FRACTION;
    let height = width / CARD_ASPECT_RATIO;
    if (height > frameHeight * MAX_BOX_FRACTION) {
      height = frameHeight * MAX_BOX_FRACTION;
      width = height * CARD_ASPECT_RATIO;
    }
    const left = (frameWidth - width) / 2;
    const top = (frameHeight - height) / 2;
    return { left, top, right: left + width, bottom: top + height };
  }

  private captureFrame(): Promise<Blob | null> {
    const video = this.videoRef.nativeElement;
    const canvas = this.canvasRef.nativeElement;
    if (!video.videoWidth || !video.videoHeight) {
      return Promise.resolve(null);
    }
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const context = canvas.getContext('2d');
    if (!context) {
      return Promise.resolve(null);
    }
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    return new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.85));
  }

  private identify(frame: Blob): void {
    this.identifying = true;
    this.paused = true;
    this.scanService.identify(frame, this.guideBoxPixels, this.scanLanguage).subscribe({
      next: (result) => {
        this.identifying = false;
        console.debug('[Card Scan] identify result:', result);
        if (result.matched) {
          this.onMatch(result);
        } else {
          this.onMiss(result);
        }
      },
      error: (error) => {
        console.error('[Card Scan] identify request failed:', error);
        this.identifying = false;
        this.paused = false;
      },
    });
  }

  private onMatch(result: ScanResult): void {
    this.result = result;
    this.resultTimer = setTimeout(() => this.resume(), RESULT_DISPLAY_MS);
    this.addToRecentScans(result);
  }

  private addToRecentScans(result: ScanResult): void {
    this.recentScans = [result, ...this.recentScans].slice(0, RECENT_SCANS_LIMIT);
  }

  private onMiss(result: ScanResult): void {
    if (result.candidates.length > 0) {
      this.candidates = result.candidates;
      this.paused = true;
    } else {
      this.noMatch = true;
      this.paused = false;
    }
  }

  selectCandidate(candidate: ScanCandidate): void {
    this.candidates = [];
    this.onMatch({
      matched: true,
      card: candidate.card,
      owned: candidate.owned,
      variants: candidate.variants,
      candidates: [],
    });
  }

  dismissCandidates(): void {
    this.candidates = [];
    this.resume();
  }

  private resume(): void {
    this.result = null;
    this.paused = false;
  }
}
