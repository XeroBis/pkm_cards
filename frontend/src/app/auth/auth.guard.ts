import { inject } from '@angular/core';
import { CanActivateFn } from '@angular/router';
import { map } from 'rxjs';

import { AuthService } from './auth.service';

export const authGuard: CanActivateFn = () => {
  const authService = inject(AuthService);
  return authService.checkSession().pipe(
    map((ok) => {
      if (ok) return true;
      authService.redirectToLogin();
      return false;
    }),
  );
};
