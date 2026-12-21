const PUBLIC_ROUTES = new Set(['/', '/login', '/forgot-password', '/set-password', '/privacy']);
export const isPublicRoute = (pathname) => PUBLIC_ROUTES.has((pathname.toLowerCase().replace(/\/+$/, '') || '/'));

// Keep the root URL an entry point, never a marketing page. A signed-in
// account with no home reaches the existing no-access screen at /pos.
export const entryDestination = (token, home) => token ? (home || '/pos') : '/login';
