import { describe, expect, it, vi } from 'vitest';
import { loginAndLoadProfile } from '../src/services/loginSession';

const makeStorage = (initial = {}) => {
  const values = new Map(Object.entries(initial));
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
    snapshot: () => Object.fromEntries(values),
  };
};

const makeClearSession = (storage) => () => {
  ['token', 'refreshToken', 'user'].forEach((key) => storage.removeItem(key));
};

describe('login session bootstrap', () => {
  it('clears stale credentials before login and stores the verified profile', async () => {
    const storage = makeStorage({
      token: 'old-invalid-access',
      refreshToken: 'old-invalid-refresh',
      user: '{"roles":["HR_MANAGER"]}',
    });
    const clearSession = makeClearSession(storage);
    const api = {
      post: vi.fn(async () => {
        expect(storage.getItem('token')).toBeNull();
        expect(storage.getItem('refreshToken')).toBeNull();
        return { data: { access: 'new-access', refresh: 'new-refresh' } };
      }),
      get: vi.fn(async () => {
        expect(storage.getItem('token')).toBe('new-access');
        expect(storage.getItem('refreshToken')).toBe('new-refresh');
        return { data: { username: 'hr-user', roles: ['HR_MANAGER'] } };
      }),
    };

    const profile = await loginAndLoadProfile({
      api,
      username: '  hr-user ',
      password: 'secret',
      storage,
      clearSession,
    });

    expect(api.post).toHaveBeenCalledWith('/auth/login/', {
      username: 'hr-user',
      password: 'secret',
    });
    expect(profile.roles).toEqual(['HR_MANAGER']);
    expect(storage.getItem('user')).toBe(JSON.stringify(profile));
  });

  it('clears newly issued tokens when profile bootstrap fails', async () => {
    const storage = makeStorage({ token: 'stale', refreshToken: 'stale-refresh' });
    const clearSession = makeClearSession(storage);
    const api = {
      post: vi.fn(async () => ({ data: { access: 'new-access', refresh: 'new-refresh' } })),
      get: vi.fn(async () => {
        throw { response: { status: 401, data: { detail: 'Given token not valid for any token type' } } };
      }),
    };

    await expect(loginAndLoadProfile({
      api,
      username: 'hr-user',
      password: 'secret',
      storage,
      clearSession,
    })).rejects.toMatchObject({ response: { status: 401 } });

    expect(storage.snapshot()).toEqual({});
  });

  it('does not preserve a partial session when the token response is malformed', async () => {
    const storage = makeStorage({ token: 'stale', refreshToken: 'stale-refresh', user: 'old-profile' });
    const clearSession = makeClearSession(storage);
    const api = { post: vi.fn(async () => ({ data: { access: 'new-access' } })), get: vi.fn() };

    await expect(loginAndLoadProfile({
      api,
      username: 'hr-user',
      password: 'secret',
      storage,
      clearSession,
    })).rejects.toThrow('The server response did not include valid access and refresh tokens.');

    expect(api.get).not.toHaveBeenCalled();
    expect(storage.snapshot()).toEqual({});
  });
});
