import React from 'react';
import { act, create } from 'react-test-renderer';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import toast from 'react-hot-toast';
import api from '../services/api';
import Staff from './Staff';
import AccessManagement from './AccessManagement';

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

const label = (text) => view.root.findAllByType('label').find((node) => node.children[0]?.trim?.() === text);
const change = (name, value, type = 'input') => act(() => {
  label(name).findByType(type).props.onChange({ target: { value } });
});
const submit = () => act(async () => view.root.findByType('form').props.onSubmit({ preventDefault() {} }));

async function addEmployee(business_type = 'RETAIL') {
  api.get.mockImplementation(async (path) => ({ data: { results:
    path === '/branches/' ? [{ id: 'branch', name: 'Westlands' }]
      : path === '/business-units/' ? [{ id: 'dining', name: 'Dining', branch: 'branch', is_active: true }]
      : path === '/tills/' ? [{ id: 't1', name: 'Till 1', branch: 'branch', is_active: true }]
      : path === '/roles/' ? [{ id: 'cashier-role', name: 'CASHIER' }] : [],
  } }));
  api.post.mockResolvedValue({ data: { id: 'employee' } });
  await act(async () => {
    view = create(
      <MemoryRouter initialEntries={['/access']}>
        <Routes>
          <Route path="/access" element={<AccessManagement />} />
          <Route path="/staff" element={<Staff user={{ business_type }} />} />
        </Routes>
      </MemoryRouter>,
    );
  });
  const link = view.root.findByType('a');
  expect(link.children).toEqual(['Add employee']);
  await act(async () => link.props.onClick({ button: 0, preventDefault() {} }));
  change('First name', 'Amina');
  change('Last name', 'Otieno');
  change('Employee role', 'cashier-role', 'select');
}

it('requires and submits the hybrid cashier station', async () => {
  await addEmployee('HYBRID');
  change('Username', 'amina01');
  change('Permanent password', 'Garden!48-House');
  change('Confirm password', 'Garden!48-House');
  await submit();
  expect(api.post).not.toHaveBeenCalled();
  change('Assigned department', 'dining', 'select');
  change('Assigned till', 't1', 'select');
  await submit();
  expect(api.post).toHaveBeenCalledWith('/employees/', expect.objectContaining({
    assigned_unit: 'dining', assigned_till: 't1',
  }));
});

it('opens direct staff access and submits a username and password without email', async () => {
  await addEmployee();
  change('Username', 'amina01');
  change('Permanent password', 'Garden!48-House');
  change('Confirm password', 'Garden!48-House');
  await submit();
  expect(api.post).toHaveBeenCalledWith('/employees/', expect.objectContaining({
    first_name: 'Amina', last_name: 'Otieno', email: '',
    username: 'amina01', password: 'Garden!48-House',
    branch: 'branch', role: 'cashier-role', create_login: true,
  }));
  expect(api.post.mock.calls[0][1]).not.toHaveProperty('confirmPassword');
  expect(view.root.findAllByType('form')).toHaveLength(0);
});

it('rejects mismatched passwords and omits credentials when saving only a record', async () => {
  await addEmployee();
  change('Username', 'amina01');
  change('Permanent password', 'Garden!48-House');
  change('Confirm password', 'Garden!49-House');
  await submit();
  expect(api.post).not.toHaveBeenCalled();
  expect(toast.error).toHaveBeenCalledWith('Passwords do not match.');
  act(() => view.root.findByProps({ type: 'checkbox' }).props.onChange({ target: { checked: false } }));
  await submit();
  const payload = api.post.mock.calls[0][1];
  expect(payload).not.toHaveProperty('password');
  expect(payload).not.toHaveProperty('username');
  expect(payload).not.toHaveProperty('create_login');
});

it('keeps non-active employees record-only', async () => {
  await addEmployee();
  change('Employment status', 'SUSPENDED', 'select');
  expect(view.root.findByProps({ type: 'checkbox' }).props.disabled).toBe(true);
  expect(view.root.findAllByProps({ type: 'password' })).toHaveLength(0);
});
