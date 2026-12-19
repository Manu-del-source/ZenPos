import React from 'react';
import { act, create } from 'react-test-renderer';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import WorkspaceHeader from '../src/components/WorkspaceHeader';

let view;
const logout = vi.fn();

function renderHeader(paths) {
  vi.stubGlobal('document', { addEventListener: vi.fn(), removeEventListener: vi.fn() });
  const items = paths.map((to) => ({ to, label: to.slice(1), icon: () => null }));
  act(() => {
    view = create(
      <MemoryRouter initialEntries={[paths[0]]}>
        <WorkspaceHeader user={{ username: 'demo_owner' }} home={paths[0]} items={items} onLogout={logout} />
      </MemoryRouter>,
    );
  });
  return view.root;
}

afterEach(() => {
  act(() => view.unmount());
  vi.unstubAllGlobals();
  logout.mockClear();
});

it('groups permitted links, highlights the active section and opens one menu at a time', () => {
  const root = renderHeader(['/stock-counts', '/inventory', '/shift', '/orders', '/pos']);
  const nav = root.findByType('nav');
  const tabs = nav.findAllByType('button');
  expect(tabs.map((tab) => tab.children[0])).toEqual(['Sales', 'Inventory']);
  expect(tabs[1].props['data-current']).toBe(true);
  act(() => tabs[1].props.onClick({}));
  expect(nav.findAllByType('a').map((link) => link.props.href)).toEqual(['/inventory', '/stock-counts']);
  act(() => tabs[0].props.onClick({}));
  expect(nav.findAllByType('a').map((link) => link.props.href)).toEqual(['/orders', '/shift']);
  expect(root.findByProps({ className: 'workspace-sale' }).props.to).toBe('/pos');
});

it('shows a single allowed page directly and keeps account actions available without POS access', () => {
  const root = renderHeader(['/kitchen']);
  expect(root.findByType('nav').findByType('a').props.href).toBe('/kitchen');
  expect(root.findAllByProps({ className: 'workspace-sale' })).toHaveLength(0);
  act(() => root.findByProps({ 'aria-label': 'Open menu' }).props.onClick());
  act(() => root.findByProps({ 'aria-label': 'Account for demo_owner' }).props.onClick({}));
  expect(root.findByProps({ 'aria-label': 'Open menu' }).props['aria-expanded']).toBe(false);
  const panel = root.findByProps({ className: 'workspace-panel' });
  expect(panel.findByType('a').props.href).toBe('/privacy');
  act(() => panel.findByType('button').props.onClick());
  expect(logout).toHaveBeenCalledOnce();
});

it('omits the empty menu button when only checkout is allowed', () => {
  const root = renderHeader(['/pos']);
  expect(root.findAllByProps({ 'aria-label': 'Open menu' })).toHaveLength(0);
  expect(root.findByType('nav').findAllByType('a')).toHaveLength(0);
});
