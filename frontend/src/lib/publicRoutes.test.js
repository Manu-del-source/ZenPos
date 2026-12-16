import { expect, it } from 'vitest';
import { isPublicRoute } from './publicRoutes';

it('keeps privacy and auth routes available independently of workspace access', () => {
  for (const path of ['/', '/login', '/forgot-password', '/set-password', '/privacy', '/privacy/', '/Privacy']) {
    expect(isPublicRoute(path)).toBe(true);
  }
  for (const path of ['/privacy/admin', '/orders', '/pos', '/customers', '/super-admin']) {
    expect(isPublicRoute(path)).toBe(false);
  }
});
