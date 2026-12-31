// The database scope spans tills and shifts. The server derives the cashier
// and organization from the authenticated user on every request.
export function heldKey(me, branch, unit) {
  if (!me?.id || !me.organization || !branch) return null;
  return JSON.stringify([me.organization.id ?? me.organization, me.id, branch, unit || '']);
}

export function reference() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
}

export function holdPayload(cart) {
  const basket = basketSnapshot(cart);
  if (!validBasket(basket)) throw new Error('Check the basket before holding it.');
  return { save: reference(), lines: basket.lines.map(({ id, barcode, quantity }) => ({ id, barcode, quantity })) };
}

export function checkedRows(data) {
  if (!Array.isArray(data?.results) || !data.results.every(row => row.id && validBasket(row))) {
    throw new Error('Held sales could not be verified.');
  }
  return data.results;
}

export function basketSnapshot(cart) {
  return {
    at: Date.now(),
    lines: cart.map(({ id, name, registerBarcode, quantity }) => ({
      id, name, barcode: registerBarcode, quantity,
    })),
  };
}

function validBasket(row) {
  return Number.isFinite(row?.at) && Array.isArray(row.lines) && row.lines.length > 0 &&
    new Set(row.lines.map(line => line?.id)).size === row.lines.length &&
    row.lines.every(line => line?.id && typeof line.name === 'string' &&
      typeof line.barcode === 'string' && line.barcode.trim() &&
      Number.isFinite(line.quantity) && line.quantity > 0 &&
      Number.isSafeInteger(Math.round(line.quantity * 1000)) &&
      Math.abs(line.quantity * 1000 - Math.round(line.quantity * 1000)) < 1e-8);
}

// A weighted barcode may describe a single pack. Keep the combined basket
// weight and re-fetch the catalogue, stock, taxes and price for this branch.
export async function resolveHeld(basket, branch, api, signal) {
  const items = [];
  for (const { id, name, barcode, quantity } of basket.lines) {
    const { data } = barcode === 'ZP-ID:' + id
      ? await api.post('/sales/register/', {op:'resume',branch,term:id}, {signal, timeout:15000})
      : await api.get('/products/search/', { params: { branch, barcode }, signal, timeout: 15000 });
    if (data?.id !== id || data.is_active === false ||
        (!data.unit_allows_fraction && !Number.isInteger(quantity))) {
      throw new Error('Check the label for ' + name + ' before resuming.');
    }
    if (data.track_inventory && !(Number(data.stock_level) >= quantity)) {
      throw new Error('Insufficient stock for ' + name + '. The sale is still held.');
    }
    items.push({ ...data, registerBarcode: barcode, quantity });
  }
  return items;
}
