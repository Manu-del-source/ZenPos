import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import api from '../services/api';
import Staff from './Staff';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
  apiError: (_error, fallback) => fallback,
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

let view;
afterEach(() => {
  if (view) act(() => view.unmount());
  view = undefined;
  vi.resetAllMocks();
});

it('creates a staff login only through an explicit email invitation', async () => {
  api.get.mockImplementation(async (path) => ({ data: { results:
    path === '/branches/' ? [{ id: 'branch', name: 'Westlands' }]
      : path === '/roles/' ? [{ id: 'cashier-role', name: 'CASHIER' }] : [],
  } }));
  api.post.mockResolvedValue({ data: { id: 'employee' } });
  await act(async () => { view = create(<Staff user={{ business_type: 'RETAIL' }} />); });
  const add = view.root.findAllByType('button').find((button) => button.children.some((child) => typeof child === 'string' && child.trim() === 'New employee'));
  await act(async () => { add.props.onClick(); });
  const change = (placeholder, value) => view.root.findByProps({ placeholder }).props.onChange({ target: { value } });
  await act(async () => { change('First name', 'Amina'); });
  await act(async () => { change('Last name', 'Otieno'); });
  await act(async () => { change('Email', 'amina@example.com'); });
  const role = view.root.findAllByType('select').find((select) => select.findAllByType('option').some((option) => option.props.value === 'cashier-role'));
  await act(async () => { role.props.onChange({ target: { value: 'cashier-role' } }); });
  await act(async () => {
    view.root.findByProps({ type: 'checkbox' }).props.onChange({ target: { checked: true } });
  });
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/employees/', expect.objectContaining({
    first_name: 'Amina', last_name: 'Otieno', email: 'amina@example.com',
    branch: 'branch', role: 'cashier-role', create_login: true,
  }));
  expect(api.post).not.toHaveBeenCalledWith('/users/', expect.anything());
});
