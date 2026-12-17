import { beforeEach, describe, expect, it } from 'vitest';
import { usePOSStore } from './posStore';

const product = { id: 'milk', name: 'Milk', price: '116.00', track_inventory: true, stock_level: 3, tax_rate_rate: '16', tax_rate_is_inclusive: true };
const store = () => usePOSStore.getState();
beforeEach(() => store().clearCart());

describe('barcode cart', () => {
  it('repeated scans increment a single row', () => {
    store().addToCart(product);
    store().addToCart(product);
    expect(store().cart).toHaveLength(1);
    expect(store().cart[0].quantity).toBe(2);
  });
  it('does not add scans beyond stock', () => {
    for (let i = 0; i < 5; i++) store().addToCart(product);
    expect(store().cart[0].quantity).toBe(3);
  });
  it('bounds typed and button quantities by stock and positive integers', () => {
    store().addToCart(product);
    store().setQuantity(product.id, 50);
    expect(store().cart[0].quantity).toBe(3);
    store().updateQuantity(product.id, 1);
    expect(store().cart[0].quantity).toBe(3);
    store().setQuantity(product.id, -1);
    expect(store().cart[0].quantity).toBe(1);
    store().setQuantity(product.id, Infinity);
    expect(store().cart[0].quantity).toBe(1);
  });
  it('computes inclusive VAT and transaction totals', () => {
    store().addToCart(product, 2);
    expect(store().getSubtotal()).toBe(200);
    expect(store().getTaxTotal()).toBe(32);
    expect(store().getTotal()).toBe(232);
  });
  it('computes exclusive VAT', () => {
    store().addToCart({ ...product, price: 100, tax_rate_is_inclusive: false });
    expect(store().getTotal()).toBe(116);
    expect(store().getTaxTotal()).toBe(16);
  });
  it('keeps fractional quantities at milliunit precision and prices them in cents', () => {
    const weighted = {
      id: 'apples', name: 'Apples', price: '250.00', track_inventory: true,
      stock_level: '3.000', unit_allows_fraction: true, unit_abbreviation: 'kg',
      tax_rate_rate: null, tax_rate_is_inclusive: null,
    };
    store().addToCart(weighted, '1.250');
    expect(store().cart[0].quantity).toBe(1.25);
    expect(store().getTotal()).toBe(312.5);
    store().setQuantity('apples', '0.333');
    expect(store().cart[0].quantity).toBe(0.333);
    expect(store().getTotal()).toBe(83.25);
  });
  it('rejects inactive and unavailable products and supports removal/clear', () => {
    store().addToCart({ ...product, stock_level: 0 });
    store().addToCart({ ...product, is_active: false });
    expect(store().cart).toHaveLength(0);
    store().addToCart(product);
    store().removeFromCart(product.id);
    expect(store().cart).toHaveLength(0);
    store().addToCart(product);
    store().clearCart();
    expect(store().getTotal()).toBe(0);
  });
});
