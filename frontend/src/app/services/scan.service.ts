import { HttpClient } from '@angular/common/http';
import { Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '../../environments/environment';
import { ScanResult } from '../models/card.model';

@Injectable({ providedIn: 'root' })
export class ScanService {
  private readonly baseUrl = `${environment.apiUrl}/scan`;

  constructor(private readonly http: HttpClient) {}

  identify(
    frame: Blob,
    guideBox: { left: number; top: number; right: number; bottom: number } | null,
    language: 'en' | 'fr',
  ): Observable<ScanResult> {
    const formData = new FormData();
    formData.append('frame', frame, 'frame.jpg');
    formData.append('language', language);
    if (guideBox) {
      formData.append('left', String(guideBox.left));
      formData.append('top', String(guideBox.top));
      formData.append('right', String(guideBox.right));
      formData.append('bottom', String(guideBox.bottom));
    }
    return this.http.post<ScanResult>(`${this.baseUrl}/identify`, formData);
  }
}
