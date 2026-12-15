export const restaurantEnabled = (user) =>
  Boolean(user?.organization && !user?.is_superuser &&
    ['RESTAURANT', 'HYBRID'].includes(user?.business_type));

export const hasPermission = (user, code) =>
  Boolean(user?.is_superuser || (Array.isArray(user?.permissions) && user.permissions.includes(code)));

export const restaurantRole = (name) => ['WAITER', 'KITCHEN_STAFF'].includes(name);

export const loginDestination = (user) => {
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
