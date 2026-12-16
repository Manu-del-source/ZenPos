import React from 'react';
import { act, create } from 'react-test-renderer';
import { MemoryRouter } from 'react-router-dom';
import { expect, it } from 'vitest';
import Privacy from './Privacy';

it('renders the privacy notice with storage, rights and a contact route', async () => {
  let view;
  try {
    await act(async () => {
      view = create(<MemoryRouter><Privacy /></MemoryRouter>);
    });
    expect(view.root.findByType('h1').children).toEqual(['Privacy notice']);
    expect(view.root.findByProps({ id: 'browser-storage' })).toBeDefined();
    expect(view.root.findByProps({ href: 'https://www.odpc.go.ke/contact-us/' })).toBeDefined();
    expect(view.root.findAllByType('a').some((node) => node.props.href === '/privacy')).toBe(true);
  } finally {
    if (view) act(() => view.unmount());
  }
});
