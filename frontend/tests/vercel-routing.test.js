import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const vercelConfigPath = fileURLToPath(new URL('../vercel.json', import.meta.url));
const config = JSON.parse(readFileSync(vercelConfigPath, 'utf8'));

describe('Vercel API rewrites', () => {
  it('forwards the API root to Django before the SPA fallback', () => {
    const apiRoot = config.rewrites.find((rule) => rule.source === '/api/v2');
    const fallback = config.rewrites.find((rule) => rule.destination === '/index.html');

    expect(apiRoot).toBeDefined();
    expect(apiRoot.destination).toBe('https://zenpos-ef02.onrender.com/api/v2/');
    expect(config.rewrites.indexOf(apiRoot)).toBeLessThan(config.rewrites.indexOf(fallback));
  });

  it.each([
    '/api/v2/auth/login/',
    '/api/v2/auth/refresh/',
    '/api/v2/auth/logout/',
    '/api/v2/sales/',
  ])('forwards %s to the backend instead of the SPA', (pathname) => {
    const apiRule = config.rewrites.find((rule) => rule.source === '/api/v2/:path(.*)');
    const match = pathname.match(/^\/api\/v2\/(.*)$/);

    expect(apiRule).toBeDefined();
    expect(match).not.toBeNull();
    expect(apiRule.destination.replace(':path', match[1])).toBe(
      `https://zenpos-ef02.onrender.com${pathname}`,
    );
    expect(config.rewrites.indexOf(apiRule)).toBeLessThan(
      config.rewrites.findIndex((rule) => rule.destination === '/index.html'),
    );
  });
});
