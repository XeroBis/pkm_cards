export const environment = {
  production: false,
  apiUrl: 'http://localhost:8000/api',
  imageBaseUrl: 'http://localhost:8000',
  // No vps-edge/auth-service in dev — the backend runs with REQUIRE_AUTH=false
  // (see backend/auth.py) and requireAuth below skips the login guard/refresh
  // flow entirely, matching that.
  authServiceUrl: 'http://localhost:8100',
  csrfCookieName: 'csrf_token',
  requireAuth: false,
};
