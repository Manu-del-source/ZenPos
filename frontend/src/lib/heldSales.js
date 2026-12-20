// Baskets are local to the signed-in operator in this tab. No prices, customer
// details, tender, payment state or stock reservations are saved here.
export function heldKey(me, branch, unit, till, session) {
  if (!me?.id || !me.organization || !branch) return null;
  const org = me.organization.id ?? me.organization;
  return 'zenpos.held.v1.' + JSON.stringify([org, me.id, branch, unit, till, session]);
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

export function readHeld(key) {
  if (!key) return [];
  try {
    const rows = JSON.parse(sessionStorage.getItem(key) || '[]');
    return Array.isArray(rows) && rows.every(validBasket) ? rows : null;
  } catch {
    return null;
  }
}

export function writeHeld(key, rows) {
  if (!key || !rows.every(validBasket)) return false;
  try {
    if (rows.length) sessionStorage.setItem(key, JSON.stringify(rows));
    else sessionStorage.removeItem(key);
    return true;
  } catch {
    return false;
  }
}

// A weighted barcode may describe a single pack. Keep the combined basket
// weight and re-fetch the catalogue, stock, taxes and price for this branch.
export async function resolveHeld(basket, branch, api, signal) {
  const items = [];
  for (const { id, name, barcode, quantity } of basket.lines) {
    const { data } = await api.get('/products/search/', { params: { branch, barcode }, signal, timeout: 15000 });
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
