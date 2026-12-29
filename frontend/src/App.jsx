import React, { Suspense, lazy, useEffect, useState } from 'react';

// The phone scanner page (and its ZXing camera code) loads only on a phone
// that opens /scanner — never on the cashier terminal's POS bundle path.
const MobileScanner = lazy(() => import('./pages/MobileScanner'));
const IntelligentScanWorkspace = lazy(() => import('./pages/IntelligentScanWorkspace'));
import { BrowserRouter as Router, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import {
  LayoutDashboard, ShoppingCart, Package, ReceiptText, Users, Settings,
  LogOut, ShieldAlert, Truck, ClipboardList,
  PackageCheck, ScrollText, ArrowLeftRight, Contact, BarChart3, ShieldCheck,
  ClipboardCheck, FileText, Wallet, Utensils, ChefHat, ScanBarcode,
} from 'lucide-react';
import WorkspaceHeader from './components/WorkspaceHeader';
import POS from './pages/POS';
import Shift from './pages/Shift';
import Login from './pages/Login';
import PasswordReset from './pages/PasswordReset';
import Dashboard from './pages/Dashboard';
import ManagementShell from './components/ManagementShell';
import { cashierTerminal, managementHome, restaurantEnabled } from './lib/restaurantAccess';
import Inventory from './pages/Inventory';
import Orders from './pages/Orders';
import Customers from './pages/Customers';
import Loyalty from './pages/Loyalty';
import Suppliers from './pages/Suppliers';
import PurchaseOrders from './pages/PurchaseOrders';
import GoodsReceiving from './pages/GoodsReceiving';
import StockLedger from './pages/StockLedger';
import StockCounts from './pages/StockCounts';
import Transfers from './pages/Transfers';
import Staff from './pages/Staff';
import AccessManagement from './pages/AccessManagement';
import Reports from './pages/Reports';
import Etims from './pages/Etims';
import Privacy from './pages/Privacy';
import { entryDestination, isPublicRoute } from './lib/publicRoutes';
import SettingsPage from './pages/Settings';
import SuperAdmin from './pages/SuperAdmin';
import RestaurantSetup from './pages/RestaurantSetup';
import RestaurantOrders from './pages/RestaurantOrders';
import KitchenDisplay from './pages/KitchenDisplay';
import { stationHome } from './lib/station';
import { logout } from './services/api';
import useOfflineSync from './hooks/useOfflineSync';
import { Toaster } from 'react-hot-toast';

/** Permission codes are read from the server's `/auth/me/`; hiding a menu item
 * is a convenience, never a control — every endpoint re-checks server-side. */
export const can = (user, code) => {
  if (!user) return false;
  if (user.is_superuser) return true;
  if (cashierTerminal(user) && (code === 'products.view' || code.startsWith('inventory.'))) return false;
  if (user.cashier_station && !user.cashier_station.restaurant && code.startsWith('restaurant.')) return false;
  return Array.isArray(user.permissions) && user.permissions.includes(code);
};

// Each entry names the permission the API actually enforces for that screen,
// so a cashier is not shown a menu item that answers 403.
const NAV_ITEMS = [
  { to: '/pos', label: 'Point of Sale', icon: ShoppingCart, permission: 'sales.create' },
  { to: '/shift', label: 'My Shift', icon: Wallet, permission: 'cash.open' },
  { to: '/orders', label: 'Sales', icon: ReceiptText, permission: 'sales.view' },
  { to: '/restaurant-orders', label: 'Restaurant orders', icon: Utensils, permission: 'restaurant.orders.view', restaurantOnly: true },
  { to: '/restaurant-setup', label: 'Restaurant setup', icon: Settings, permission: 'restaurant.setup.manage', restaurantOnly: true },
  { to: '/kitchen', label: 'Kitchen display', icon: ChefHat, permission: 'restaurant.kitchen.view', restaurantOnly: true },
  { to: '/inventory', label: 'Inventory', icon: Package, permission: ['inventory.view', 'products.view'] },
  { to: '/scan-workspace', label: 'Scan workspace', icon: ScanBarcode, tenantOnly: true,
    permission: ['inventory.view', 'products.view', 'products.create', 'purchases.create', 'purchases.receive', 'inventory.adjust'] },
  { to: '/suppliers', label: 'Suppliers', icon: Truck, permission: ['purchases.view', 'purchases.create'] },
  { to: '/purchase-orders', label: 'Purchase Orders', icon: ClipboardList, permission: ['purchases.view', 'purchases.create'] },
  { to: '/goods-receiving', label: 'Goods Receiving', icon: PackageCheck, permission: ['purchases.view', 'purchases.create'] },
  { to: '/stock-ledger', label: 'Stock Ledger', icon: ScrollText, permission: 'inventory.view', excludeRoles: ['CASHIER'] },
  { to: '/stock-counts', label: 'Stock Take', icon: ClipboardCheck, permission: 'inventory.adjust' },
  { to: '/transfers', label: 'Transfers', icon: ArrowLeftRight, permission: 'inventory.transfer' },
  { to: '/customers', label: 'Customers', icon: Users, permission: 'customers.manage' },
  { to: '/loyalty', label: 'Loyalty points', icon: Users, permission: 'customers.manage' },
  { to: '/staff', label: 'Staff', icon: Contact, permission: 'users.manage' },
  { to: '/access', label: 'Access & roles', icon: ShieldCheck, permission: 'users.manage', tenantOnly: true },
  { to: '/dashboard', label: 'Overview', icon: LayoutDashboard, permission: ['reports.view', 'users.manage'] },
  { to: '/reports', label: 'Reports', icon: BarChart3, permission: 'reports.view' },
  { to: '/etims', label: 'eTIMS Invoices', icon: FileText, permission: 'sales.view', excludeRoles: ['CASHIER'] },
];

const MANAGEMENT_ITEMS = [
  { to: '/settings', label: 'Settings', icon: Settings, permission: 'settings.manage' },
  { to: '/super-admin', label: 'Super Admin', icon: ShieldCheck, platformOnly: true },
];

const allowsNavigation = (user, item) => {
  if (item.platformOnly) return Boolean(user?.is_superuser);
  if (item.tenantOnly && user?.is_superuser) return false;
  if (item.restaurantOnly && !restaurantEnabled(user)) return false;
  if (!user?.is_superuser && (item.excludeRoles || []).some((role) => (user?.roles || []).includes(role))) return false;
  const codes = Array.isArray(item.permission) ? item.permission : [item.permission];
  return codes.some((code) => can(user, code));
};

/** The first screen this account may actually open. */
export const homePath = (user) => {
  const station = stationHome(user);
  if (station) return station;
  const management = managementHome(user);
  if (management) return management;
  const roleNames = Array.isArray(user?.roles) ? user.roles : [];
  if ((roleNames.includes('HR_MANAGER') || roleNames.includes('MANAGER')) &&
      (can(user, 'reports.view') || can(user, 'users.manage'))) return '/dashboard';
  return [...NAV_ITEMS, ...MANAGEMENT_ITEMS].find((item) => allowsNavigation(user, item))?.to || null;
};

const readAuth = () => {
  const token = localStorage.getItem('token');
  let user = {};
  try {
    user = JSON.parse(localStorage.getItem('user') || '{}') || {};
  } catch {
    localStorage.removeItem('user');
    user = {};
  }
  return { token, user };
};

const ProtectedRoute = ({ children }) => {
  const token = localStorage.getItem('token');
  return token ? children : <Navigate to="/login" replace />;
};

const PermissionRoute = ({ children, user, permission, excludeRoles = [], restaurantOnly = false }) => {
  const roleBlocked = !user?.is_superuser && excludeRoles.some((role) => (user?.roles || []).includes(role));
  const allowed = !roleBlocked && (!restaurantOnly || restaurantEnabled(user)) && (Array.isArray(permission) ? permission : [permission]).some((code) => can(user, code));
  return allowed ? children : <Navigate to={homePath(user) || '/login'} replace />;
};

const AppLayout = ({ token, user, handleLogout }) => {
  const { pathname } = useLocation();
  const [registerBar, setRegisterBar] = useState(null);
  const [receiptAction, setReceiptAction] = useState(null);
  // The phone scanner owns /scanner outright: it must work with no cashier
  // login on the phone, and must not be redirected into the workspace when
  // the phone browser happens to hold an old cashier session.
  if (pathname.toLowerCase().replace(/\/+$/, '') === '/scanner') {
    return (
      <main className="zen-public-shell">
        <Suspense fallback={<div className="page-shell"><p role="status">Opening the phone scanner…</p></div>}>
          <MobileScanner />
        </Suspense>
      </main>
    );
  }
  const isPublicAuthRoute = isPublicRoute(pathname);
  const showAppNav = Boolean(token) && !isPublicAuthRoute;
  if (showAppNav && !homePath(user)) {
    return (
      <div className="page-shell grid min-h-screen place-items-center">
        <section className="panel max-w-md p-8 text-center">
          <ShieldAlert className="mx-auto mb-3 text-amber-400" size={34} />
          <h1 className="page-title">No access yet</h1>
          <p className="page-subtitle">
            This account is signed in but has no role assigned. Ask an administrator to give you a role before using the till.
          </p>
          <button className="btn-secondary mt-6 w-full" onClick={handleLogout}>
            <LogOut size={17} /> Sign out
          </button>
        </section>
      </div>
    );
  }

  if (!showAppNav) {
    const entry = entryDestination(token, token ? homePath(user) : null);
    return (
      <main className="zen-public-shell min-h-screen">
        <Routes>
          <Route path="/login" element={token ? <Navigate to={entry} replace /> : <Login />} />
          <Route path="/forgot-password" element={<PasswordReset />} />
          <Route path="/set-password" element={<PasswordReset />} />
          <Route path="/" element={<Navigate to={entry} replace />} />
          <Route path="/privacy" element={<Privacy />} />
          <Route path="*" element={<Navigate to={entry} replace />} />
        </Routes>
      </main>
    );
  }

  const station = stationHome(user);
  const retailCashier = !station && cashierTerminal(user) && can(user, 'sales.create') && !can(user, 'tills.manage');
  const items = [...NAV_ITEMS, ...MANAGEMENT_ITEMS].filter((item) =>
    allowsNavigation(user, item) && !(retailCashier && item.to === '/shift') && !(station && item.to === '/pos'));

  const management = !station && managementHome(user) &&
    !['/pos', '/shift', '/restaurant-orders', '/kitchen'].includes(pathname);
  const Shell = management ? ManagementShell : React.Fragment;
  const shellProps = management ? { user, items, onLogout: handleLogout } : {};
  return (
    <div className="zen-app-shell min-h-screen text-[#171715]">
      <Shell {...shellProps}>
      {!management && <WorkspaceHeader
        receiptAction={pathname === '/pos' ? receiptAction : null}
        key={pathname}
        registerRef={['/pos', '/restaurant-orders'].includes(pathname) ? setRegisterBar : undefined}
        user={user}
        home={homePath(user)}
        items={items}
        onLogout={handleLogout}
      />}
      <div className="zen-main">
        <main className="zen-page min-h-[calc(100vh-4rem)]">
          <Routes>
            <Route path="/pos" element={<ProtectedRoute><PermissionRoute user={user} permission="sales.create">{station ? <Navigate to={station} replace /> : <POS registerBar={registerBar} setReceiptAction={setReceiptAction} />}</PermissionRoute></ProtectedRoute>} />
            <Route path="/shift" element={<ProtectedRoute><PermissionRoute user={user} permission="cash.open">{retailCashier ? <Navigate to="/pos" replace /> : <Shift user={user} />}</PermissionRoute></ProtectedRoute>} />
            <Route path="/inventory" element={<ProtectedRoute><PermissionRoute user={user} permission={['inventory.view', 'products.view']}><Inventory user={user} /></PermissionRoute></ProtectedRoute>} />
            <Route path="/scan-workspace" element={<ProtectedRoute><PermissionRoute user={user} permission={['inventory.view', 'products.view', 'products.create', 'purchases.create', 'purchases.receive', 'inventory.adjust']}><Suspense fallback={<p role="status">Opening the intelligent scan workspace…</p>}><IntelligentScanWorkspace user={user} /></Suspense></PermissionRoute></ProtectedRoute>} />
            <Route path="/suppliers" element={<ProtectedRoute><PermissionRoute user={user} permission={["purchases.view", "purchases.create"]}><Suppliers /></PermissionRoute></ProtectedRoute>} />
            <Route path="/purchase-orders" element={<ProtectedRoute><PermissionRoute user={user} permission={["purchases.view", "purchases.create"]}><PurchaseOrders /></PermissionRoute></ProtectedRoute>} />
            <Route path="/goods-receiving" element={<ProtectedRoute><PermissionRoute user={user} permission={["purchases.view", "purchases.create"]}><GoodsReceiving /></PermissionRoute></ProtectedRoute>} />
            <Route path="/stock-ledger" element={<ProtectedRoute><PermissionRoute user={user} permission="inventory.view" excludeRoles={["CASHIER"]}><StockLedger /></PermissionRoute></ProtectedRoute>} />
            <Route path="/stock-counts" element={<ProtectedRoute><PermissionRoute user={user} permission="inventory.adjust"><StockCounts /></PermissionRoute></ProtectedRoute>} />
            <Route path="/transfers" element={<ProtectedRoute><PermissionRoute user={user} permission="inventory.transfer"><Transfers /></PermissionRoute></ProtectedRoute>} />
            <Route path="/customers" element={<ProtectedRoute><PermissionRoute user={user} permission="customers.manage"><Customers /></PermissionRoute></ProtectedRoute>} />
            <Route path="/loyalty" element={<ProtectedRoute><PermissionRoute user={user} permission="customers.manage"><Loyalty /></PermissionRoute></ProtectedRoute>} />
            <Route path="/staff" element={<ProtectedRoute><PermissionRoute user={user} permission="users.manage"><Staff user={user} /></PermissionRoute></ProtectedRoute>} />
            <Route path="/access" element={<ProtectedRoute><PermissionRoute user={user} permission="users.manage"><AccessManagement /></PermissionRoute></ProtectedRoute>} />
            <Route path="/reports" element={<ProtectedRoute><PermissionRoute user={user} permission="reports.view"><Reports user={user} /></PermissionRoute></ProtectedRoute>} />
            <Route path="/etims" element={<ProtectedRoute><PermissionRoute user={user} permission="sales.view" excludeRoles={["CASHIER"]}><Etims /></PermissionRoute></ProtectedRoute>} />
            <Route path="/orders" element={<ProtectedRoute><PermissionRoute user={user} permission="sales.view"><Orders /></PermissionRoute></ProtectedRoute>} />
            <Route path="/restaurant-orders" element={<ProtectedRoute><PermissionRoute user={user} permission="restaurant.orders.view" restaurantOnly><RestaurantOrders user={user} registerBar={registerBar} /></PermissionRoute></ProtectedRoute>} />
            <Route path="/restaurant-setup" element={<ProtectedRoute><PermissionRoute user={user} permission="restaurant.setup.manage" restaurantOnly><RestaurantSetup user={user} /></PermissionRoute></ProtectedRoute>} />
            <Route path="/kitchen" element={<ProtectedRoute><PermissionRoute user={user} permission="restaurant.kitchen.view" restaurantOnly><KitchenDisplay user={user} /></PermissionRoute></ProtectedRoute>} />
            <Route path="/dashboard" element={<ProtectedRoute><PermissionRoute user={user} permission={["reports.view", "users.manage"]}><Dashboard key={user.id} user={user} /></PermissionRoute></ProtectedRoute>} />
            <Route path="/settings" element={<ProtectedRoute><PermissionRoute user={user} permission="settings.manage"><SettingsPage user={user} /></PermissionRoute></ProtectedRoute>} />
            <Route path="/super-admin" element={<ProtectedRoute>{user?.is_superuser ? <SuperAdmin /> : <Navigate to={homePath(user) || '/login'} replace />}</ProtectedRoute>} />
            <Route path="*" element={<Navigate to={homePath(user) || '/login'} replace />} />
          </Routes>
        </main>
      </div>
      </Shell>
    </div>
  );
};

function App() {
  const [auth, setAuth] = useState(readAuth);
  // Reads its own token (localStorage, per request) so a queue can sync from
  // any page after a re-login, not just the one the hook was mounted on.
  useOfflineSync();

  // `localStorage` is not reactive, and Login writes to it before navigating.
  // Without re-reading it here (on the event Login fires, or on a change from
  // another tab) the shell keeps rendering the signed-out layout and bounces a
  // just-authenticated user back to /login.
  useEffect(() => {
    const sync = () => setAuth(readAuth());
    window.addEventListener('zenpos:auth', sync);
    window.addEventListener('storage', sync);
    return () => {
      window.removeEventListener('zenpos:auth', sync);
      window.removeEventListener('storage', sync);
    };
  }, []);

  const handleLogout = () => {
    logout();
  };

  return (
    <Router>
      <Toaster position="top-right" toastOptions={{ style: { background: '#172033', color: '#fff', border: '1px solid #263247' } }} />
      <AppLayout token={auth.token} user={auth.user} handleLogout={handleLogout} />
    </Router>
  );
}

export default App;



