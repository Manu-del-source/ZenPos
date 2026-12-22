// Only the USB build targets an API on the same PC. Browser connectivity
// reports network adapters, so it cannot tell us whether localhost is up.
export const isLocalTill = () => import.meta.env.VITE_LOCAL_TILL === 'true';

export const canTryApi = () =>
  isLocalTill() || typeof navigator === 'undefined' || navigator.onLine !== false;
