import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import { loginDestination } from '../lib/restaurantAccess';
import Dashboard from './Dashboard';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));
let view;
afterEach(() => {
  act(() => view?.unmount());
  vi.useRealTimers();
  vi.resetAllMocks();
});

const manager = { organization: 'shop', roles: ['ADMIN'], permissions: ['reports.view'] };
it('routes authorized management to overview without redirecting cashiers', () => {
  expect(loginDestination(manager)).toBe('/dashboard');
  expect(loginDestination({ ...manager, roles: ['ACCOUNTANT'] })).toBe('/dashboard');
  expect(loginDestination({ ...manager, roles: ['CASHIER'], permissions: ['sales.create'] })).toBe('/pos');
});

it('refreshes the selected department and clears failed results', async () => {
  vi.useFakeTimers();
  const data = {
    units: [{ id: 'd', name: 'Cafe', branch__name: 'Main' }], revenue: 1234, count: 1,
    currency: 'KES', timezone: 'Africa/Nairobi', as_of: '2026-12-20T09:00:00Z',
    payments: { CASH: 1234 }, low_count: 0, recent: [], cashiers: [], products: [],
    departments: [], trend: [{ day: '2026-12-20', amount: 1234 }], stock: [],
  };
  api.get.mockResolvedValue({ data });
  await act(async () => { view = create(<Dashboard user={manager} />); });
  expect(JSON.stringify(view.toJSON())).toContain('1,234.00');
  await act(async () => view.root.findByType('select').props.onChange({ target: { value: 'd' } }));
  expect(api.get).toHaveBeenLastCalledWith('/analytics/dashboard/', expect.objectContaining({
    params: { business_unit: 'd' },
  }));
  api.get.mockRejectedValueOnce(new Error('Disconnected'));
  await act(async () => { await vi.advanceTimersByTimeAsync(60000); });
  expect(view.root.findByProps({ role: 'alert' })).toBeTruthy();
  expect(JSON.stringify(view.toJSON())).not.toContain('1,234.00');
});

it('keeps HR on staff counts without fetching financial data', async () => {
  api.get.mockResolvedValue({ data: { count: 88, results: [] } });
  const user = { roles: ['HR_MANAGER'], permissions: ['users.manage'] };
  await act(async () => { view = create(<MemoryRouter><Dashboard user={user} /></MemoryRouter>); });
  expect(JSON.stringify(view.toJSON())).toContain('88');
  expect(api.get.mock.calls.map(call => call[0])).not.toContain('/analytics/dashboard/');
});
