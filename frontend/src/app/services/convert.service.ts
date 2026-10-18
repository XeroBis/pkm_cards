import { HttpClient } from '@angular/common/http';
import { Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '../../environments/environment';
import { DecklistConvertResponse } from '../models/card.model';

@Injectable({ providedIn: 'root' })
export class ConvertService {
  private readonly baseUrl = `${environment.apiUrl}/convert`;

  constructor(private readonly http: HttpClient) {}

  convertDecklist(text: string, includeSets = true): Observable<DecklistConvertResponse> {
    return this.http.post<DecklistConvertResponse>(`${this.baseUrl}/decklist`, {
      text,
      include_sets: includeSets,
    });
  }
}
