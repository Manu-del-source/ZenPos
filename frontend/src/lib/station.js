// Per browser, scoped to the signed-in organisation. Never a grant of access.
const keyFor = (user) => {
  const id = user?.organization?.id ?? user?.organization;
  if (!id || typeof id === 'object' || user?.is_superuser ||
      !['RESTAURANT', 'HYBRID'].includes(user?.business_type)) return null;
  return 'zenpos.restaurantStation.v1.' + id;
};

export function readStation(user) {
  if (user?.cashier_station) return user.cashier_station.restaurant ? user.cashier_station : null;
  const key = keyFor(user);
  if (!key || typeof window === 'undefined') return null;
  try {
    const value = window.localStorage.getItem(key);
    if (!value) return null;
    const config = JSON.parse(value);
    if (config?.branch && config.unit && config.till) return config;
  } catch { /* Don't silently switch to a different register. */ }
  return { invalid: true };
}

export function saveStation(user, config) {
  const key = keyFor(user);
  if (!key) throw new Error('No restaurant organisation selected.');
  const storage = window.localStorage;
  if (config) storage.setItem(key, JSON.stringify(config));
  else storage.removeItem(key);
  for (const name of ['pos.till', 'pos.till.branch', 'pos.cashSession', 'pos.branch']) {
    storage.removeItem(name);
  }
  window.dispatchEvent(new Event('zenpos:auth'));
}

export function stationHome(user) {
  if (!readStation(user)) return null;
  if (user.permissions?.includes('restaurant.orders.view')) return '/restaurant-orders';
  if (user.permissions?.includes('restaurant.kitchen.view')) return '/kitchen';
  return null;
}

export function stationTills(rows, user) {
  const station = user?.cashier_station || readStation(user);
  return rows.filter(row => row.is_active && (!station ||
    (station.branch === row.branch && (!station.till || station.till === row.id))));
}

export function checkoutTills(rows, user, branch) {
  return stationTills(rows, user).filter(row => row.branch === branch &&
    row.open_session && row.open_session.opened_by === user.username);
}
