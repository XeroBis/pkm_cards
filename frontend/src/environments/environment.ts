export const environment = {
  production: true,
  apiUrl: '/api',
  imageBaseUrl: '',
  // Shared login service (see documentation/decisions.md's "Authentication"
  // entry) — its /api/auth/me and /api/auth/refresh are called cross-origin
  // with credentials, and its /login page is where an unauthenticated user
  // is redirected.
  authServiceUrl: 'https://auth.alanbignon.com',
  csrfCookieName: 'csrf_token',
  requireAuth: true,
};
