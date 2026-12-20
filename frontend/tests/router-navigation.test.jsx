import React from 'react';
import { act, create } from 'react-test-renderer';
import { MemoryRouter, Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { expect, it } from 'vitest';
import { can, homePath } from '../src/App';

it('rejects legacy stock grants on both cashier terminals and keeps management access', () => {
  const permissions = ['sales.create', 'sales.view', 'restaurant.orders.view', 'products.view',
    'inventory.view', 'inventory.transfer', 'inventory.adjust'];
  const user = { organization: 'org', business_type: 'HYBRID', roles: ['CASHIER'], permissions };
  for (const restaurant of [false, true]) {
    const cashier = { ...user, cashier_station: { branch: 'b', unit: 'u', till: 't', restaurant } };
    expect(homePath(cashier)).toBe(restaurant ? '/restaurant-orders' : '/pos');
    for (const code of ['inventory.view', 'inventory.transfer', 'inventory.adjust', 'products.view']) {
      expect(can(cashier, code)).toBe(false);
      expect(can(user, code)).toBe(false);
      expect(can({ ...user, roles: ['MANAGER'] }, code)).toBe(true);
    }
    expect(can(cashier, 'sales.create')).toBe(true);
  }
});

function Location() {
  return <span data-testid="location">{useLocation().pathname}</span>;
}

it('supports SPA redirects and navigation with React Router', async () => {
  let view;
  try {
    await act(async () => {
      view = create(
        <MemoryRouter initialEntries={['/']}>
          <Location />
          <Routes>
            <Route path="/" element={<Navigate to="/login" replace />} />
            <Route path="/login" element={<NavLink to="/pos">Open checkout</NavLink>} />
            <Route path="/pos" element={<h1>Checkout</h1>} />
          </Routes>
        </MemoryRouter>,
      );
    });
    expect(view.root.findByProps({ 'data-testid': 'location' }).children).toEqual(['/login']);
    await act(async () => {
      view.root.findByType('a').props.onClick({ button: 0, preventDefault() {}, defaultPrevented: false });
    });
    expect(view.root.findByProps({ 'data-testid': 'location' }).children).toEqual(['/pos']);
    expect(view.root.findByType('h1').children).toEqual(['Checkout']);
  } finally {
    if (view) act(() => view.unmount());
  }
});
