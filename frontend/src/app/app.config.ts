import { provideHttpClient, withInterceptors, withXhr } from '@angular/common/http';
import { ApplicationConfig, provideZoneChangeDetection, isDevMode } from '@angular/core';
import { provideRouter } from '@angular/router';
import { TranslateLoader, TranslationObject, provideTranslateService } from '@ngx-translate/core';
import { Observable, of } from 'rxjs';

import { authInterceptor } from './auth/auth.interceptor';
import { routes } from './app.routes';
import { provideServiceWorker } from '@angular/service-worker';
import en from '../assets/i18n/en.json';
import fr from '../assets/i18n/fr.json';

const TRANSLATIONS: Record<string, object> = { en, fr };

class StaticLoader implements TranslateLoader {
  getTranslation(lang: string): Observable<TranslationObject> {
    return of((TRANSLATIONS[lang] ?? TRANSLATIONS['en']) as TranslationObject);
  }
}

export const appConfig: ApplicationConfig = {
  providers: [
    provideZoneChangeDetection({ eventCoalescing: true }),
    provideRouter(routes),
    provideHttpClient(withXhr(), withInterceptors([authInterceptor])),
    provideTranslateService({
      fallbackLang: 'en',
      loader: { provide: TranslateLoader, useClass: StaticLoader },
    }),
    provideServiceWorker('ngsw-worker.js', {
      enabled: !isDevMode(),
      registrationStrategy: 'registerWhenStable:30000',
    }),
  ],
};
