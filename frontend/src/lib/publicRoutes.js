// '/scanner' is the phone page: it authenticates with its own paired
// scanner-session token, never a cashier login, so it must be reachable
// signed-out (and signed-in phones must not be bounced away from it).
const PUBLIC_ROUTES = new Set(['/', '/login', '/forgot-password', '/set-password', '/privacy', '/scanner']);
export const isPublicRoute = (pathname) => PUBLIC_ROUTES.has((pathname.toLowerCase().replace(/\/+$/, '') || '/'));

// Keep the root URL an entry point, never a marketing page. A signed-in
// account with no home reaches the existing no-access screen at /pos.
export const entryDestination = (token, home) => token ? (home || '/pos') : '/login';
