import { stationHome } from './station';

export const restaurantEnabled = (user) =>
  Boolean(user?.organization && !user?.is_superuser &&
    ['RESTAURANT', 'HYBRID'].includes(user?.business_type));

export const hasPermission = (user, code) =>
  Boolean(user?.is_superuser || (Array.isArray(user?.permissions) && user.permissions.includes(code)));

// Keep the cashier workspace narrow even while a tab still has the old grants.
// An independent management role retains its own permissions outside a fixed till.
export const cashierTerminal = (user) => {
  const roles = user?.roles || [];
  return !user?.is_superuser && (Boolean(user?.cashier_station) ||
    (roles.includes('CASHIER') && roles.every(role => ['CASHIER', 'WAITER', 'KITCHEN_STAFF'].includes(role))));
};

export const restaurantCheckoutOnly = user =>
  hasPermission(user, 'sales.create') && hasPermission(user, 'sales.view') &&
  !['restaurant.orders.create', 'restaurant.orders.cancel', 'restaurant.orders.serve', 'restaurant.kitchen.ready']
    .some(code => hasPermission(user, code));

export const restaurantRole = (name) => ['WAITER', 'KITCHEN_STAFF'].includes(name);

export const managementHome = (user) => {
  if (!user?.organization || user.is_superuser || user.cashier_station) return null;
  const roles = user.roles || [];
  if (roles.some(role => ['CASHIER', 'WAITER', 'KITCHEN_STAFF'].includes(role))) return null;
  if (hasPermission(user, 'reports.view') || hasPermission(user, 'users.manage')) return '/dashboard';
  if (hasPermission(user, 'inventory.view') && !hasPermission(user, 'sales.create')) return '/inventory';
  return null;
};

export const loginDestination = (user) => {
  const station = stationHome(user);
  if (station) return station;
  const management = managementHome(user);
  if (management) return management;
  const roles = user?.roles || [];
  if (roles.includes('HR_MANAGER') || roles.includes('MANAGER')) return '/dashboard';
  if (restaurantEnabled(user) && !hasPermission(user, 'sales.create')) {
    if (hasPermission(user, 'restaurant.orders.view')) return '/restaurant-orders';
    if (hasPermission(user, 'restaurant.kitchen.view')) return '/kitchen';
  }
  return '/pos';
};

export const orderActions = (status, user) => {
  const actions = [];
  if (status === 'OPEN' && hasPermission(user, 'restaurant.orders.create')) {
    actions.push({ key: 'send', label: 'Send to kitchen' });
  }
  if (status === 'READY' && hasPermission(user, 'restaurant.orders.serve')) {
    actions.push({ key: 'serve', label: 'Mark served' });
  }
  if (['OPEN', 'SENT', 'READY'].includes(status) && hasPermission(user, 'restaurant.orders.cancel')) {
    actions.push({ key: 'cancel', label: 'Cancel order' });
  }
  return actions;
};

export const lineActions = (order, item, user) => {
  if (order.status === 'CANCELLED' || item.preparation_status === 'CANCELLED') return [];
  if (order.billing?.split) return [];
  const actions = [];
  if (item.preparation_status === 'SENT' && hasPermission(user, 'restaurant.kitchen.ready')) {
    actions.push({ key: 'ready', label: 'Ready' });
  }
  if (item.preparation_status === 'READY' && hasPermission(user, 'restaurant.orders.serve')) {
    actions.push({ key: 'serve', label: 'Serve' });
  }
  if (['OPEN', 'SENT', 'READY'].includes(item.preparation_status) &&
      order.billing?.status === 'UNBILLED' && hasPermission(user, 'restaurant.orders.cancel')) {
    actions.push({ key: 'cancel', label: 'Cancel item' });
  }
  return actions;
};

export const orderTypes = { DINE_IN: 'Dine in', TAKEAWAY: 'Takeaway', DELIVERY: 'Delivery' };
export const orderName = order => order.table_reference || orderTypes[order.order_type] || 'Takeaway';
