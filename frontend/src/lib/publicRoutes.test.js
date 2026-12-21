import { expect, it } from 'vitest';
import { entryDestination, isPublicRoute } from './publicRoutes';

it('keeps privacy and auth routes available independently of workspace access', () => {
  for (const path of ['/', '/login', '/forgot-password', '/set-password', '/privacy', '/privacy/', '/Privacy']) {
    expect(isPublicRoute(path)).toBe(true);
  }
  for (const path of ['/privacy/admin', '/orders', '/pos', '/customers', '/super-admin']) {
    expect(isPublicRoute(path)).toBe(false);
  }
});

it('opens login for signed-out users and the allowed workspace for signed-in users', () => {
  expect(entryDestination(null, '/dashboard')).toBe('/login');
  for (const home of ['/pos', '/dashboard', '/restaurant-orders', '/kitchen']) {
    expect(entryDestination('token', home)).toBe(home);
  }
  expect(entryDestination('token', null)).toBe('/pos');
});
