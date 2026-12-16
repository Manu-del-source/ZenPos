import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import DailyCloseout from './DailyCloseout';
import api from '../services/api';
import { saveCsv } from '../lib/csvDownload';

vi.mock('../services/api', () => ({
  default: { get: vi.fn() },
  apiError: (_error, fallback) => fallback,
}));
vi.mock('../lib/csvDownload', () => ({ saveCsv: vi.fn() }));

let view;
afterEach(() => {
  if (view) act(() => view.unmount());
  view = undefined;
  vi.resetAllMocks();
});

it('runs the selected business date and downloads all shifts from the same query', async () => {
  const report = {
    branch: 'Westlands', date: '2026-12-16', timezone: 'Africa/Nairobi', count: 1,
    currency: 'KES', totals: { expected_cash: '100', counted_cash: '95', cash_variance: '-5' },
    results: [{ session_id: 's', till: 'Till 1', opened_by: 'cashier', closed_at: '2026-12-16T08:00:00+03:00',
      expected_cash: '100', counted_cash: '95', cash_variance: '-5', currency: 'KES' }],
  };
  api.get.mockImplementation(async (path, options) => {
    if (path === '/branches/') return { data: { results: [{ id: 'w', name: 'Westlands' }] } };
    return { data: options.params.download ? 'csv' : report };
  });
  await act(async () => { view = create(<DailyCloseout />); });
  await act(async () => {
    view.root.findByProps({ 'aria-label': 'Closeout date' }).props.onChange({ target: { value: '2026-12-16' } });
  });
  await act(async () => { view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.get).toHaveBeenCalledWith('/cash-sessions/daily-closeout/', {
    params: { branch: 'w', date: '2026-12-16', page: 1, page_size: 50 },
  });
  expect(JSON.stringify(view.toJSON())).toContain('Till 1');
  const button = view.root.findAllByType('button').find((item) => item.children.includes('Download closeout CSV'));
  await act(async () => { await button.props.onClick(); });
  expect(api.get).toHaveBeenCalledWith('/cash-sessions/daily-closeout/', {
    params: { branch: 'w', date: '2026-12-16', download: 'csv' }, responseType: 'blob',
  });
  expect(saveCsv).toHaveBeenCalledWith('csv', 'zenpos-closeout-2026-12-16.csv');
});
