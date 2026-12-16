const PUBLIC_ROUTES = new Set(['/', '/login', '/forgot-password', '/set-password', '/privacy']);
export const isPublicRoute = (pathname) => PUBLIC_ROUTES.has((pathname.toLowerCase().replace(/\/+$/, '') || '/'));
