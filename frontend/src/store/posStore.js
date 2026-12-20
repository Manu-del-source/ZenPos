import { create } from 'zustand';

const toMilli = (value) => Math.round(Number(value) * 1000);
const roundRatio = (numerator, denominator) => Math.floor((numerator + Math.floor(denominator / 2)) / denominator);
const priceCents = (value) => {
  const [whole = '0', fraction = ''] = String(value ?? 0).split('.');
  return Number(whole) * 100 + Number((fraction + '00').slice(0, 2));
};
const rateBasisPoints = (value) => Math.round(Number(value || 0) * 100);
const dollars = (cents) => cents / 100;

/**
 * The till's cart.
 *
 * Totals here are a display convenience only: the server recomputes every
 * line from the catalogue and the sale total from those lines, and rejects a
 * client total that disagrees. Nothing in this store is trusted by the API.
 */
export const usePOSStore = create((set, get) => ({
  cart: [],

  addToCart: (product, quantity = 1) => {
    if (product.is_active === false || !Number.isFinite(Number(quantity)) || Number(quantity) <= 0) return;
    if (Math.abs(Number(quantity) * 1000 - Math.round(Number(quantity) * 1000)) > 1e-8) return;
    const normalized = product.unit_allows_fraction ? toMilli(quantity) / 1000 : Math.floor(Number(quantity));
    if (normalized <= 0) return;
    const { cart } = get();
    const current = toMilli(cart.find((item) => item.id === product.id)?.quantity || 0);
    if (product.track_inventory && current + toMilli(normalized) > toMilli(product.stock_level)) return;
    const existing = cart.find((item) => item.id === product.id);
    if (existing) {
      set({
        cart: cart.map((item) =>
          item.id === product.id
            ? { ...item, registerBarcode: product.registerBarcode ?? item.registerBarcode,
                quantity: (toMilli(item.quantity) + toMilli(normalized)) / 1000 }
            : item,
        ),
      });
    } else {
      set({ cart: [...cart, { ...product, quantity: normalized }] });
    }
  },

  setQuantity: (id, quantity) => {
    const item = get().cart.find((line) => line.id === id);
    if (!item || !Number.isFinite(Number(quantity))) return;
    const requestedRaw = Number(quantity);
    if (!Number.isFinite(requestedRaw)) return;
    if (requestedRaw <= 0) {
      if (item.unit_allows_fraction) return;
    }
    if (item.unit_allows_fraction && Math.abs(requestedRaw * 1000 - Math.round(requestedRaw * 1000)) > 1e-8) return;
    const requested = item.unit_allows_fraction
      ? Math.max(0.001, toMilli(requestedRaw) / 1000)
      : Math.max(1, Math.floor(requestedRaw));
    const next = item.track_inventory
      ? Math.min(requested, Math.max(0.001, toMilli(item.stock_level || 0) / 1000))
      : requested;
    set({
      cart: get().cart.map((item) =>
        item.id === id ? { ...item, quantity: next } : item,
      ),
    });
  },

  updateQuantity: (id, delta) => {
    const item = get().cart.find((line) => line.id === id);
    if (item) get().setQuantity(id, item.quantity + delta);
  },

  removeFromCart: (id) => {
    set({ cart: get().cart.filter((item) => item.id !== id) });
  },

  clearCart: () => set({ cart: [] }),

  // Swap only after every held line has been resolved against current stock.
  resumeCart: (cart) => set({ cart }),

  getQuantityFor: (id) => get().cart.find((item) => item.id === id)?.quantity || 0,

  getLineAmounts: (item) => {
    const grossCents = roundRatio(priceCents(item.price) * toMilli(item.quantity || 0), 1000);
    const rate = rateBasisPoints(item.tax_rate_rate);
    if (!rate || item.tax_rate_is_inclusive == null) {
      return { subtotal: dollars(grossCents), tax: 0, total: dollars(grossCents) };
    }
    if (item.tax_rate_is_inclusive) {
      const taxCents = roundRatio(grossCents * rate, 10000 + rate);
      return { subtotal: dollars(grossCents - taxCents), tax: dollars(taxCents), total: dollars(grossCents) };
    }
    const taxCents = roundRatio(grossCents * rate, 10000);
    return { subtotal: dollars(grossCents), tax: dollars(taxCents), total: dollars(grossCents + taxCents) };
  },

  getSubtotal: () =>
    dollars(get().cart.reduce((sum, item) => sum + Math.round(get().getLineAmounts(item).subtotal * 100), 0)),

  getTaxTotal: () =>
    dollars(get().cart.reduce((sum, item) => sum + Math.round(get().getLineAmounts(item).tax * 100), 0)),

  getLineTotal: (item) => get().getLineAmounts(item).total,

  getTotal: () =>
    dollars(get().cart.reduce((sum, item) => sum + Math.round(get().getLineAmounts(item).total * 100), 0)),

  getCount: () => get().cart.length,
}));
