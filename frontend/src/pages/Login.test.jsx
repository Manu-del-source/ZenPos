import React from 'react';
import { act, create } from 'react-test-renderer';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import Login from './Login';
import { loginAndLoadProfile } from '../services/loginSession';

vi.mock('../services/api', () => ({ default: {}, apiError: () => 'Invalid credentials', clearSession: vi.fn() }));
vi.mock('../services/loginSession', () => ({ loginAndLoadProfile: vi.fn() }));

it('keeps staff sign-in focused and conceals the password again on submission', async () => {
  vi.stubGlobal('window', { addEventListener: vi.fn(), removeEventListener: vi.fn(), localStorage: {} });
  vi.stubGlobal('document', { getElementById: () => null });
  let view;
  try {
    act(() => { view = create(<MemoryRouter><Login /></MemoryRouter>); });
    const { root } = view;
    expect(root.findAllByType('a').map(a => a.props.href)).not.toContain('/forgot-password');
    const field = name => root.findByProps({ name });
    expect(field('password').props.type).toBe('password');
    act(() => {
      field('username').props.onChange({ target: { value: 'ian' } });
      field('password').props.onChange({ target: { value: 'sample' } });
      root.findByProps({ 'aria-label': 'Show password' }).props.onClick();
    });
    expect(field('password').props.type).toBe('text');
    loginAndLoadProfile.mockRejectedValueOnce(new Error('Invalid credentials'));
    await act(async () => root.findByType('form').props.onSubmit({ preventDefault: vi.fn() }));
    expect(loginAndLoadProfile).toHaveBeenCalledWith(expect.objectContaining({ username: 'ian', password: 'sample' }));
    expect(field('password').props.type).toBe('password');
    expect(root.findByProps({ role: 'alert' }).children).toContain('Invalid credentials');
  } finally {
    act(() => view?.unmount());
    vi.unstubAllGlobals();
  }
});
