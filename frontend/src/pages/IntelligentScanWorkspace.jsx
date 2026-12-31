import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Archive, ClipboardList, FileStack, PackagePlus, PackageOpen, RefreshCw, ScanBarcode } from 'lucide-react';
import api, { apiError } from '../services/api';
import { ackScanEvent } from '../services/scannerApi';
import { unwrap } from '../lib/stockDocuments';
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
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [referenceWarning, setReferenceWarning] = useState('');
  const [activeTab, setActiveTab] = useState(initial.current.tab);
  const [visited, setVisited] = useState(() => new Set([initial.current.tab]));
  const [registrationSeed, setRegistrationSeed] = useState(null);
  const [receivingSeed, setReceivingSeed] = useState(null);
  const [printDoc, setPrintDoc] = useState(null);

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
      const [categories, brands, units, taxRates, suppliers] = await Promise.allSettled([
        api.get('/categories/', { params: { page_size: 200 } }),
        api.get('/brands/', { params: { page_size: 200 } }),
        api.get('/units/', { params: { page_size: 200 } }),
        api.get('/tax-rates/', { params: { page_size: 100 } }),
        api.get('/suppliers/', { params: { page_size: 200 } }),
      ]);
      const value = (result) => result.status === 'fulfilled' ? unwrap(result.value.data) : [];
      setReferences({
        categories: value(categories), brands: value(brands), units: value(units),
        taxRates: value(taxRates), suppliers: value(suppliers),
      });
      const failed = [categories, brands, units, taxRates, suppliers].filter((result) => result.status === 'rejected').length;
      setReferenceWarning(failed ? 'Some lists are unavailable. Check your account permissions if an option is missing.' : '');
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
      setError('You don’t have permission to register products.');
      return;
    }
    setRegistrationSeed(seed);
    setActiveTab('register');
  }, [currentUser]);

  const changeBranch = (value) => {
    setBranch(value);
    setRegistrationSeed(null);
    setReceivingSeed(null);
    setPrintDoc(null);
  };

  const common = { branch, branches, onAcknowledge: acknowledge, onRegister: openRegistration };
  const icons = { lookup: ScanBarcode, register: PackagePlus, receiving: PackageOpen, count: ClipboardList, bulk: FileStack };
  const receive = seed => {
    setReceivingSeed(seed);
    setActiveTab('receiving');
  };
  return (
    <div className="stock-workbench intel-workspace">
      <header className="inventory-top">
        <div><Link to="/inventory"><Archive size={14} /> Inventory</Link><h1>Scan workspace</h1></div>
        <div className="inventory-controls">
          <label><span className="stock-label">Active branch</span>
            <select className="stock-input" aria-label="Workspace branch" value={branch}
              disabled={loading || !branches.length} onChange={e => changeBranch(e.target.value)}>
              {!branches.length && <option value="">No active branch available</option>}
              {branches.map(row => <option key={row.id} value={row.id}>{row.name} ({row.code})</option>)}
            </select>
          </label>
          <button type="button" className="stock-button" onClick={load} disabled={loading} aria-label="Refresh workspace" title="Refresh workspace"><RefreshCw size={16} /></button>
        </div>
      </header>
      {error && <p className="stock-error" role="alert">{error}</p>}
      {referenceWarning && <p className="intel-binding-note" role="status">{referenceWarning}</p>}
      {loading && <p role="status" className="intel-empty">Loading inventory…</p>}

      {!loading && !error && <>
        <nav className="intel-tabs" aria-label="Inventory tasks">{visibleTabs.map((tab) =>
          <button type="button" key={tab.id} className={activeTab === tab.id ? 'is-active' : ''} aria-current={activeTab === tab.id ? 'page' : undefined}
            onClick={() => setActiveTab(tab.id)}>{React.createElement(icons[tab.id], { size: 17 })}{tab.label}</button>)}</nav>
        {!visibleTabs.length && <p className="stock-error" role="alert">You do not have access to inventory tasks.</p>}
        <div className="intel-layout">
          <div className="intel-main-panel">
            {visited.has('lookup') && permitted(currentUser, TABS[0].permissions) && <div hidden={activeTab !== 'lookup'}>
              <IntelLookupPanel key={`lookup-${branch}`} branch={branch} active={activeTab === 'lookup'}
                onRegister={permitted(currentUser, TABS[1].permissions) ? openRegistration : null}
                onReceive={branch && permitted(currentUser, TABS[2].permissions) ? receive : null} /></div>}
            {visited.has('register') && permitted(currentUser, TABS[1].permissions) && <div hidden={activeTab !== 'register'}>
              <IntelRegistrationPanel key={`register-${branch}`} {...common} references={references} seed={registrationSeed}
                onSeedConsumed={() => setRegistrationSeed(null)} /></div>}
            {visited.has('receiving') && permitted(currentUser, TABS[2].permissions) && <div hidden={activeTab !== 'receiving'}>
              <IntelReceivingPanel key={`receiving-${branch}`} {...common} suppliers={references.suppliers} seed={receivingSeed}
                initialGrn={initial.current.grn} initialPo={initial.current.po} onSeedConsumed={() => setReceivingSeed(null)} /></div>}
            {visited.has('count') && permitted(currentUser, TABS[3].permissions) && <div hidden={activeTab !== 'count'}>
              <IntelStockCountPanel key={`count-${branch}`} {...common} onPrint={setPrintDoc} /></div>}
            {visited.has('bulk') && permitted(currentUser, TABS[4].permissions) && <div hidden={activeTab !== 'bulk'}>
              <IntelBulkRegistrationPanel key={`bulk-${branch}`} branch={branch} branches={branches} /></div>}
          </div>
          <div className="stock-actions">
            {activeTab === 'receiving' && <Link to="/goods-receiving" className="stock-button">View goods receipts</Link>}
            {activeTab === 'count' && <Link to="/stock-counts" className="stock-button">View stock counts</Link>}
          </div>
        </div>
      </>}
      {printDoc && <StockPrintPreview document={printDoc} onClose={() => setPrintDoc(null)} />}
    </div>
  );
}
