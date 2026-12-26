import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Boxes, RefreshCw, ScanBarcode } from 'lucide-react';
import api, { apiError } from '../services/api';
import { ackScanEvent } from '../services/scannerApi';
import { getProductIntelSettings } from '../services/productIntelApi';
import { tabForMode } from '../lib/intelligentScan';
import { unwrap } from '../lib/stockDocuments';
import InventoryScannerPanel from '../components/InventoryScannerPanel';
import IntelLookupPanel from '../components/IntelLookupPanel';
import IntelRegistrationPanel from '../components/IntelRegistrationPanel';
import IntelReceivingPanel from '../components/IntelReceivingPanel';
import IntelStockCountPanel from '../components/IntelStockCountPanel';
import IntelBulkRegistrationPanel from '../components/IntelBulkRegistrationPanel';
import StockPrintPreview from '../components/StockPrintPreview';
import '../styles/stock-workbench.css';
import '../styles/intelligent-scan.css';

const TABS = [
  { id: 'lookup', label: 'Lookup', permissions: ['products.view', 'inventory.view'] },
  { id: 'register', label: 'Register', permissions: ['products.create'] },
  { id: 'receiving', label: 'Receiving', permissions: ['purchases.create', 'purchases.receive'] },
  { id: 'count', label: 'Stock count', permissions: ['inventory.adjust'] },
  { id: 'bulk', label: 'Bulk drafts', permissions: ['products.create'] },
];
const EMPTY_REFERENCES = { categories: [], brands: [], units: [], taxRates: [], suppliers: [] };
const permitted = (user, codes) => Boolean(user?.is_superuser || codes.some((code) => user?.permissions?.includes(code)));

export default function IntelligentScanWorkspace({ user }) {
  const [params] = useSearchParams();
  const initial = useRef({
    tab: params.get('tab') || (params.get('po') || params.get('grn') ? 'receiving' : 'lookup'),
    po: params.get('po') || '',
    grn: params.get('grn') || '',
    branch: params.get('branch') || '',
  });
  const [currentUser, setCurrentUser] = useState(user || {});
  const [branches, setBranches] = useState([]);
  const [branch, setBranch] = useState(initial.current.branch);
  const [references, setReferences] = useState(EMPTY_REFERENCES);
  const [settings, setSettings] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [referenceWarning, setReferenceWarning] = useState('');
  const [activeTab, setActiveTab] = useState(initial.current.tab);
  const [visited, setVisited] = useState(() => new Set([initial.current.tab]));
  const [scannerMode, setScannerMode] = useState('STOCK_LOOKUP');
  const [operation, setOperation] = useState('main');
  const [lookupSeed, setLookupSeed] = useState(null);
  const [registrationSeed, setRegistrationSeed] = useState(null);
  const [receivingSeed, setReceivingSeed] = useState(null);
  const [countSeed, setCountSeed] = useState(null);
  const [printDoc, setPrintDoc] = useState(null);
  const [refreshToken, setRefreshToken] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [{ data: me }, { data: branchData }] = await Promise.all([
        api.get('/auth/me/'),
        api.get('/branches/', { params: { page_size: 100 } }),
      ]);
      setCurrentUser(me);
      // Keep the existing app shell's cached identity in step with the fresh
      // server permissions and the employee binding used by this workspace.
      try { window.localStorage.setItem('user', JSON.stringify(me)); } catch { /* storage is optional */ }
      const rows = unwrap(branchData).filter((row) => row.is_active !== false);
      setBranches(rows);
      setBranch((current) => {
        if (current && rows.some((row) => row.id === current)) return current;
        const preferred = me.employee?.branch || me.default_branch || me.branch_ids?.[0];
        return rows.some((row) => row.id === preferred) ? preferred : rows[0]?.id || '';
      });
      const [categories, brands, units, taxRates, suppliers, intelSettings] = await Promise.allSettled([
        api.get('/categories/', { params: { page_size: 200 } }),
        api.get('/brands/', { params: { page_size: 200 } }),
        api.get('/units/', { params: { page_size: 200 } }),
        api.get('/tax-rates/', { params: { page_size: 100 } }),
        api.get('/suppliers/', { params: { page_size: 200 } }),
        getProductIntelSettings(),
      ]);
      const value = (result) => result.status === 'fulfilled' ? unwrap(result.value.data) : [];
      setReferences({
        categories: value(categories), brands: value(brands), units: value(units),
        taxRates: value(taxRates), suppliers: value(suppliers),
      });
      setSettings(intelSettings.status === 'fulfilled' ? intelSettings.value.data : null);
      const failed = [categories, brands, units, taxRates, suppliers].filter((result) => result.status === 'rejected').length;
      setReferenceWarning(failed ? 'Some reference lists are unavailable with your current permissions. You can still enter manual values; the API validates every tenant UUID.' : '');
    } catch (err) {
      setError(apiError(err, 'Could not load the intelligent scan workspace.'));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const visibleTabs = useMemo(() => TABS.filter((tab) => permitted(currentUser, tab.permissions)), [currentUser]);
  useEffect(() => {
    if (!visibleTabs.length) return;
    if (!visibleTabs.some((tab) => tab.id === activeTab)) setActiveTab(visibleTabs[0].id);
  }, [activeTab, visibleTabs]);
  useEffect(() => {
    setVisited((current) => new Set([...current, activeTab]));
  }, [activeTab]);

  const acknowledge = useCallback(async (event, outcome, product, reason = '') => {
    const { data } = await ackScanEvent(event.id, {
      outcome,
      product: product || null,
      mode: event.mode,
      operation: event.operation,
      reason,
    });
    // An idempotent retry returns the recorded outcome. Never display a later
    // request as successful if the phone had already been acknowledged differently.
    if (data.status === 'ACKED' && data.outcome !== outcome) {
      throw new Error(`This phone scan was already acknowledged as ${data.outcome}.`);
    }
    return data;
  }, []);

  const openRegistration = useCallback((seed) => {
    if (!permitted(currentUser, ['products.create'])) {
      setError('Registering a product requires products.create. The original scan remains pending.');
      return;
    }
    setRegistrationSeed({
      ...seed,
      // Registration acknowledgements are valid only for a registration-bound
      // event. Lookup/receiving events remain in their own exact queue.
      event: seed.event?.mode === 'PRODUCT_REGISTRATION' ? seed.event : null,
    });
    setActiveTab('register');
  }, [currentUser]);

  const loadScannerEvent = useCallback((event) => {
    const tab = tabForMode(event.mode);
    setScannerMode(event.mode);
    setOperation(event.operation);
    setActiveTab(tab);
    const seed = { barcode: event.barcode, barcode_format: event.barcode_format || '', event };
    if (tab === 'register') setRegistrationSeed(seed);
    else if (tab === 'receiving') setReceivingSeed(seed);
    else if (tab === 'count') setCountSeed(seed);
    else setLookupSeed(seed);
  }, []);

  const changeBranch = (value) => {
    setBranch(value);
    setLookupSeed(null);
    setRegistrationSeed(null);
    setReceivingSeed(null);
    setCountSeed(null);
    setPrintDoc(null);
  };

  const employee = currentUser.employee || null;
  const common = { branch, branches, onAcknowledge: acknowledge, onRegister: openRegistration };
  return (
    <div className="stock-workbench intel-workspace">
      <header className="stock-heading"><div><h1><ScanBarcode size={25} /> Intelligent scan workspace</h1>
        <p>Lookup, confirmed registration, draft receiving and physical counts — with explicit stock-posting boundaries.</p></div>
        <div className="stock-actions"><button type="button" className="stock-button" disabled={loading} onClick={load}><RefreshCw size={14} /> Refresh</button>
          <Link className="stock-button" to="/inventory">Inventory</Link><Link className="stock-button" to="/goods-receiving">Goods receiving</Link>
          <Link className="stock-button" to="/stock-counts">Stock counts</Link></div></header>

      <section className="stock-card intel-context-bar" aria-label="Workspace context">
        <label><span className="stock-label">Active branch</span><select className="stock-input" aria-label="Workspace branch"
          value={branch} disabled={loading || !branches.length} onChange={(e) => changeBranch(e.target.value)}>
          {!branches.length && <option value="">No active branch available</option>}
          {branches.map((row) => <option key={row.id} value={row.id}>{row.name} ({row.code})</option>)}</select></label>
        <div><span className="stock-label">Signed in</span><strong>{currentUser.first_name || currentUser.username} {currentUser.last_name}</strong>
          <small>{branches.find((row) => row.id === branch)?.organization_name || currentUser.organization || 'Organization context unavailable'}</small></div>
        <div><span className="stock-label">Lookup / AI / sharing</span><strong>{settings ? `${settings.external_lookup_enabled ? 'External on' : 'External off'} · ${settings.ai_recognition_enabled ? 'AI on' : 'AI off'} · ${settings.shared_catalog_opt_in ? 'Sharing on' : 'Sharing off'}` : 'Settings unavailable'}</strong>
          <small>Features are opt-in; manual workflows remain available.</small></div>
      </section>
      {error && <p className="stock-error" role="alert">{error}</p>}
      {referenceWarning && <p className="intel-binding-note" role="status">{referenceWarning}</p>}
      {loading && <p role="status" className="intel-empty">Loading server permissions, branches and catalogue references…</p>}

      {!loading && !error && <>
        <nav className="intel-tabs" aria-label="Intelligent scan workflows">{visibleTabs.map((tab) =>
          <button type="button" key={tab.id} className={activeTab === tab.id ? 'is-active' : ''} aria-current={activeTab === tab.id ? 'page' : undefined}
            onClick={() => setActiveTab(tab.id)}>{tab.label}</button>)}</nav>
        {!visibleTabs.length && <p className="stock-error" role="alert">Your account has no intelligent workflow permission.</p>}
        <div className="intel-layout">
          <div className="intel-main-panel">
            {visited.has('lookup') && permitted(currentUser, TABS[0].permissions) && <div hidden={activeTab !== 'lookup'}>
              <IntelLookupPanel key={`lookup-${branch}`} {...common} seed={lookupSeed} mode={scannerMode}
                onSeedConsumed={() => setLookupSeed(null)} /></div>}
            {visited.has('register') && permitted(currentUser, TABS[1].permissions) && <div hidden={activeTab !== 'register'}>
              <IntelRegistrationPanel key={`register-${branch}`} {...common} references={references} seed={registrationSeed}
                onSeedConsumed={() => setRegistrationSeed(null)} /></div>}
            {visited.has('receiving') && permitted(currentUser, TABS[2].permissions) && <div hidden={activeTab !== 'receiving'}>
              <IntelReceivingPanel key={`receiving-${branch}`} {...common} suppliers={references.suppliers} seed={receivingSeed}
                initialGrn={initial.current.grn} initialPo={initial.current.po} onSeedConsumed={() => setReceivingSeed(null)} /></div>}
            {visited.has('count') && permitted(currentUser, TABS[3].permissions) && <div hidden={activeTab !== 'count'}>
              <IntelStockCountPanel key={`count-${branch}`} {...common} seed={countSeed} onSeedConsumed={() => setCountSeed(null)} onPrint={setPrintDoc} /></div>}
            {visited.has('bulk') && permitted(currentUser, TABS[4].permissions) && <div hidden={activeTab !== 'bulk'}>
              <IntelBulkRegistrationPanel key={`bulk-${branch}`} branch={branch} branches={branches} /></div>}
          </div>
          <aside className="intel-scanner-aside">
            <InventoryScannerPanel activeTab={activeTab} branchId={branch} employee={employee} mode={scannerMode} operation={operation}
              onModeChange={(mode) => { setScannerMode(mode); setActiveTab(tabForMode(mode)); }}
              onOperationChange={setOperation} onLoadEvent={loadScannerEvent} onAcknowledge={acknowledge}
              refreshToken={refreshToken} />
            <button type="button" className="stock-button intel-poll-button" onClick={() => setRefreshToken((value) => value + 1)}>
              <Boxes size={14} /> Reconnect polling</button>
            <p className="intel-binding-note">Tabs do not change the phone binding. Use the scanner panel’s mode/operation controls deliberately; changing them revokes the previous phone.</p>
          </aside>
        </div>
      </>}
      {printDoc && <StockPrintPreview document={printDoc} onClose={() => setPrintDoc(null)} />}
    </div>
  );
}
