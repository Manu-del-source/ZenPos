import { isLocalTill } from '../services/localTill';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle, Banknote, CheckCircle2, ChevronLeft, CloudOff, Keyboard, Minus,
  Package, Plus, Printer, RefreshCw, ScanBarcode, ShoppingBag, Smartphone, Store, Trash2, Wallet, X,
} from 'lucide-react';
import toast from 'react-hot-toast';
import qz from 'qz-tray';
import api, { apiError } from '../services/api';
import useOfflineSync from '../hooks/useOfflineSync';
import RegisterActions, { RegisterDialog } from '../components/RegisterActions';
import { heldKey } from '../lib/heldSales';
import './Register.css';
import ReceiptPrinter from '../components/ReceiptPrinter';
import SaleReceipt from '../components/SaleReceipt';
import ManualMpesaPayment from '../components/ManualMpesaPayment';
import PhoneScannerModal from '../components/PhoneScannerModal';
import { ackScanEvent, fetchPendingScans, listScannerSessions, rowsOf } from '../services/scannerApi';
import { readDraft, writeDraft } from '../lib/checkoutDraft';
import { usePOSStore } from '../store/posStore';

const money = (value) => Number(value || 0).toLocaleString('en-KE', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const MPESA_POLL_INTERVAL_MS = 2000;
const MPESA_POLL_ATTEMPTS = 30;
const newClientReference = () => {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID();
  return `ref-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
};

const isTypingTarget = (target) =>
  target instanceof HTMLElement &&
  (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT');

const Shortcuts = ({ open, onClose }) => {
  if (!open) return null;
  const rows = [
    ['F1', 'Show this list'],
    ['F2', 'Focus barcode box'],
    ['Enter', 'Add barcode or review sale if empty'],
    ['F3', 'Take cash payment'],
    ['F4', 'Open M-Pesa payment'],
    ['F8', 'Open checkout, confirm payment or print a saved receipt'],
    ['Esc', 'Go back one step'],
  ];
  return (
    <RegisterDialog title="Keyboard shortcuts" close={onClose}>
      <dl className="divide-y divide-slate-200">
        {rows.map(([key, label]) => (
          <div key={key} className="flex items-center justify-between gap-3 py-3">
            <dt className="text-sm text-slate-700">{label}</dt>
            <dd><kbd className="kbd">{key}</kbd></dd>
          </div>
        ))}
      </dl>
    </RegisterDialog>
  );
};

/**
 * The till's offline status strip.
 *
 * It shows, in order of urgency: a queue that could not be read (a human
 * must look at the device), sales the server refused (money already taken —
 * the cashier decides), sales still waiting on a connection, the offline
 * state itself, and the sales most recently recovered so the cashier can
 * see that the queue really did drain.
 */
const OfflineBanner = ({ online, queued, conflicts, history, corruptWarning, onRetry, busy }) => {
  const anything = corruptWarning || conflicts.length > 0 || queued.length > 0 || !online || history.length > 0;
  if (!anything) return null;
  const queuedTotal = queued.reduce((sum, entry) => sum + Number(entry.snapshot?.total || 0), 0);
  return (
    <div className="mb-4 space-y-2" role="status" aria-live="polite">
      {corruptWarning && (
        <div className="flex items-start gap-3 rounded-xl border border-red-900/60 bg-red-500/10 px-4 py-3 text-sm text-red-800">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" />
          <span>
            The offline queue on this till could not be read, so it has been set aside for review.
            Do not take further cash sales until a supervisor has checked this device.
          </span>
        </div>
      )}
      {conflicts.map((entry) => (
        <div key={entry.clientReference} className="flex items-start justify-between gap-3 rounded-xl border border-red-900/60 bg-red-500/10 px-4 py-3 text-sm text-red-800">
          <div className="flex items-start gap-3">
            <AlertTriangle size={16} className="mt-0.5 shrink-0" />
            <span>
              A queued sale of <b>KES {money(entry.snapshot?.total || 0)}</b> was not recorded:{' '}
              {entry.conflict?.message || 'unknown error'}
            </span>
          </div>
          <button
            className="btn-secondary shrink-0 !px-3 !py-1 text-xs"
            onClick={() => onRetry(entry.clientReference)}
            disabled={busy || !online}
          >
            Retry
          </button>
        </div>
      ))}
      {queued.length > 0 && (
        <div className="flex items-start gap-3 rounded-xl border border-amber-900/60 bg-amber-500/10 px-4 py-3 text-sm text-amber-900">
          <CloudOff size={16} className="mt-0.5 shrink-0" />
          <span>
            {queued.length} queued sale{queued.length === 1 ? '' : 's'} (KES {money(queuedTotal)}) waiting
            to be recorded{online ? ' — syncing now…' : ' until the connection returns'}.
          </span>
        </div>
      )}
      {!online && (
        <div className="flex items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-700">
          <CloudOff size={16} className="mt-0.5 shrink-0" />
          <span>
            Offline. Cash sales are saved on this till and record automatically when the connection
            returns; M-Pesa is unavailable until it is back.
          </span>
        </div>
      )}
      {history.length > 0 && (
        <div className="flex items-start gap-3 rounded-xl border border-emerald-900/50 bg-emerald-500/10 px-4 py-3 text-sm text-amber-900">
          <CheckCircle2 size={16} className="mt-0.5 shrink-0" />
          <span>
            Recorded from the offline queue:{' '}
            {history.slice(-5).map((record) => record.saleNumber || record.clientReference.slice(0, 8)).join(', ')}
          </span>
        </div>
      )}
    </div>
  );
};

export default function POS({ registerBar } = {}) {
  const cart = usePOSStore((state) => state.cart);
  const addToCart = usePOSStore((state) => state.addToCart);
  const setQuantity = usePOSStore((state) => state.setQuantity);
  const updateQuantity = usePOSStore((state) => state.updateQuantity);
  const removeFromCart = usePOSStore((state) => state.removeFromCart);
  const clearCart = usePOSStore((state) => state.clearCart);
  const getTotal = usePOSStore((state) => state.getTotal);
  const getSubtotal = usePOSStore((state) => state.getSubtotal);
  const getTaxTotal = usePOSStore((state) => state.getTaxTotal);
  const getLineTotal = usePOSStore((state) => state.getLineTotal);
  const getCount = usePOSStore((state) => state.getCount);
  const getQuantityFor = usePOSStore((state) => state.getQuantityFor);

  const {
    online,
    queued,
    conflicts,
    history,
    corruptWarning,
    enqueue,
    retryConflict,
  } = useOfflineSync();

  const [searchTerm, setSearchTerm] = useState('');
  const [scanError, setScanError] = useState('');
  const [scanning, setScanning] = useState(false);
  const [branches, setBranches] = useState([]);
  const [businessUnits, setBusinessUnits] = useState([]);
  const [businessUnitId, setBusinessUnitId] = useState('');
  const [businessUnitsLoading, setBusinessUnitsLoading] = useState(false);
  const [businessUnitsError, setBusinessUnitsError] = useState('');
  const [me, setMe] = useState(null);
  const [profileError, setProfileError] = useState(false);
  const [branchId, setBranchId] = useState(() => localStorage.getItem('pos.branch') || '');
  const [step, setStep] = useState('sale');
  const paymentOrigin = useRef('sale');
  const [method, setMethod] = useState('');
  const [savedSaleTotal, setSavedSaleTotal] = useState(null);
  const [savedSaleBranch, setSavedSaleBranch] = useState(null);
  const manualAvailable = Boolean(savedSaleBranch || branchId);
  const [phone, setPhone] = useState('');
  const [cashReceived, setCashReceived] = useState('');
  const [busy, setBusy] = useState(false);
  const [statusMessage, setStatusMessage] = useState('');
  const [outcome, setOutcome] = useState(null);
  const [receiptStage, setReceiptStage] = useState('idle');
  const [receiptError, setReceiptError] = useState('');
  const [printerNames, setPrinterNames] = useState([]);
  const [selectedPrinter, setSelectedPrinter] = useState('');
  const [paper, setPaper] = useState('80mm');
  const [printerDiscoveryBusy, setPrinterDiscoveryBusy] = useState(false);
  const [showShortcuts, setShowShortcuts] = useState(false);
  const [showPhoneScanner, setShowPhoneScanner] = useState(false);
  const [phoneSession, setPhoneSession] = useState(null);

  const searchRef = useRef(null);
  const [lastScan, setLastScan] = useState(null);
  const [choice, setChoice] = useState('CASH');
  const [verifiedTill, setVerifiedTill] = useState(null);
  const station = me?.cashier_station;
  const till = localStorage.getItem('pos.till.branch') === branchId ? localStorage.getItem('pos.till') : null;
  const session = till ? localStorage.getItem('pos.cashSession') : null;
  const shift = {
    name: station?.tillName || (verifiedTill?.id === till ? verifiedTill.name : ''),
    open: Boolean(till && session && verifiedTill?.id === till && verifiedTill.branch === branchId &&
      verifiedTill.is_active && verifiedTill.open_session?.id === session &&
      verifiedTill.open_session?.opened_by === me?.username && (!station?.till || station.till === till)),
  };
  const needsShift = station && !shift.open;
  const focusScan = () => searchRef.current?.focus();
  const cartList = useRef(null);
  const scanLock = useRef(false);
  const scanQueue = useRef([]);
  const clientRef = useRef(null);
  const saleRef = useRef(null);
  const preparingManual = useRef(false);
  const manualSubmit = useRef(null);
  const pollTimer = useRef(null);
  const mounted = useRef(true);
  // Mirrors for the phone-scanner callbacks, which run outside render and
  // must see the step/busy/branch values at processing time, not at the
  // moment the phone's scan arrived.
  const stepRef = useRef(step);
  stepRef.current = step;
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const branchRef = useRef(branchId);
  branchRef.current = branchId;
  const handledRemoteScans = useRef(new Set());
  const remoteScanChain = useRef(Promise.resolve());

  const total = savedSaleTotal ?? getTotal();
  const subtotal = getSubtotal();
  const taxTotal = getTaxTotal();
  const lineCount = getCount();
  const cash = Number(cashReceived || 0);
  const validCash = /^\d+(?:\.\d{0,2})?$/.test(cashReceived) && Number.isSafeInteger(Math.round(cash * 100));
  const canPayCash = validCash && cash >= total && !busy;
  const change = validCash ? Math.max(0, Math.round(cash * 100) - Math.round(total * 100)) / 100 : 0;
  const cashShort = cash > 0 && cash < total;

  const stopPolling = useCallback(() => {
    if (pollTimer.current) {
      clearTimeout(pollTimer.current);
      pollTimer.current = null;
    }
  }, []);

  const resetSale = useCallback(() => {
    stopPolling();
    writeDraft(null);
    clientRef.current = null;
    saleRef.current = null;
    clearCart();
    setSearchTerm('');
    setScanError('');
    setLastScan(null);
    setChoice('CASH');
    setSavedSaleTotal(null);
    setSavedSaleBranch(null);
    setCashReceived('');
    setPhone('');
    setMethod('');
    setOutcome(null);
    setReceiptStage('idle');
    setReceiptError('');
    setStatusMessage('');
    setStep('sale');
    searchRef.current?.focus();
  }, [clearCart, stopPolling]);

  // --- initial data ------------------------------------------------------
  useEffect(() => {
    mounted.current = true;
    api.get('/auth/me/', { timeout: 15000 })
      .then(({ data }) => {
        setMe(data);
        localStorage.setItem('user', JSON.stringify(data));
        const ids = data?.branch_ids || [];
        if (data?.cashier_station) setBranchId(data.cashier_station.branch);
        else if (!branchId && data?.default_branch) setBranchId(data.default_branch);
        else if (!branchId && ids.length === 1) setBranchId(ids[0]);
      })
      .catch(() => setProfileError(true));

    api.get('/branches/', { params: { page_size: 100 } })
      .then(({ data }) => setBranches(Array.isArray(data) ? data : data?.results || []))
      .catch(() => setBranches([]));

    return () => {
      mounted.current = false;
      stopPolling();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (branchId) localStorage.setItem('pos.branch', branchId);
  }, [branchId]);

  useEffect(() => {
    if (!till || !session || !me) return;
    let live = true;
    const check = () => api.get('/tills/' + till + '/', { timeout: 10000 })
      .then(({ data }) => { if (live) setVerifiedTill(data); })
      .catch(() => { if (live) setVerifiedTill(null); });
    check();
    window.addEventListener('focus', check);
    return () => { live = false; window.removeEventListener('focus', check); };
  }, [till, session, me, branchId]);

  // A branch can host several departments (for example, a supermarket and
  // restaurant). Load the branch's active units and make the cashier choose
  // one before starting a sale. A single-unit branch remains automatic.
  useEffect(() => {
    let cancelled = false;
    setBusinessUnitId('');
    setBusinessUnitsError('');
    if (!branchId || !me) {
      setBusinessUnits([]);
      setBusinessUnitsLoading(false);
      return () => { cancelled = true; };
    }

    setBusinessUnitsLoading(true);
    api.get('/business-units/', { params: { branch: branchId, page_size: 100 } })
      .then(({ data }) => {
        if (cancelled) return;
        const rows = Array.isArray(data) ? data : data?.results;
        if (!Array.isArray(rows)) throw new Error('Invalid department response');
        const activeUnits = rows.filter((unit) => unit.is_active);
        setBusinessUnits(activeUnits);
        if (station) {
          const assigned = activeUnits.find(unit => unit.id === station.unit && branchId === station.branch);
          if (!assigned) setBusinessUnitsError('Assigned department unavailable. Check your assignment with a manager.');
          setBusinessUnitId(assigned?.id || '');
        } else {
          setBusinessUnitId(activeUnits.length === 1 ? activeUnits[0].id : '');
        }
      })
      .catch(() => {
        if (cancelled) return;
        setBusinessUnits([]);
        setBusinessUnitId('');
        setBusinessUnitsError('Departments could not be loaded. Check the connection before taking payment.');
      })
      .finally(() => {
        if (!cancelled) setBusinessUnitsLoading(false);
      });

    return () => { cancelled = true; };
  }, [branchId, me]);

  // --- payment status polling -------------------------------------------
  const pollPayment = useCallback(async (paymentId, saleId, attempt = 0) => {
    try {
      const { data } = await api.get(`/payments/${paymentId}/`);
      if (!mounted.current) return;

      if (data.status === 'COMPLETED') {
        if (data.sale !== saleId || data.id !== paymentId) {
          setOutcome({ status: 'stuck', saleId, paymentId, message: 'Payment details do not match this sale. Check with a supervisor before collecting again.' });
          return;
        }
        writeDraft(null);
        clientRef.current = null;
        saleRef.current = null;
        setOutcome({
          status: 'paid',
          saleId,
          saleNumber: data.sale_number,
          total: Number(data.amount || 0),
          method: data.manual_confirmation ? 'MANUAL_MPESA' : 'MPESA',
          reference: data.provider_reference,
        });
        setStep('done');
        clearCart();
        return;
      }

      if (data.status === 'FAILED') {
        writeDraft(null);
        setStatusMessage('');
        setOutcome({
          status: 'failed',
          saleId,
          message: 'The backend reports this payment failed or was cancelled. If the customer reports a debit, reconcile with Safaricom before retrying.',
        });
        return;
      }

      if (attempt + 1 >= MPESA_POLL_ATTEMPTS) {
        setOutcome({
          status: 'stuck',
          saleId,
          paymentId,
          message: 'M-Pesa has not confirmed this payment yet. Check the message on the customer\'s phone, then check again.',
        });
        return;
      }

      pollTimer.current = setTimeout(
        () => pollPayment(paymentId, saleId, attempt + 1),
        MPESA_POLL_INTERVAL_MS,
      );
    } catch (error) {
      if (!mounted.current) return;
      setOutcome({
        status: 'stuck',
        saleId,
        paymentId,
        message: apiError(error, 'Could not read the payment status. Check the connection and try again.'),
      });
    }
  }, [clearCart]);

  // Resume an unfinished sale after a refresh: the sale and its payment exist
  // on the server, so the till must pick the thread back up rather than start
  // a second sale for the same basket.
  useEffect(() => {
    const draft = readDraft();
    if (!draft?.saleId) return;
    clientRef.current = draft.clientReference || null;
    saleRef.current = draft.saleId;
    setMethod(draft.method === 'MANUAL_MPESA' ? 'MANUAL_MPESA' : 'MPESA');
    setPhone('');
    setStep('payment');
    setBusy(true);
    const resume = async () => {
      try {
        const { data: sale } = await api.get(`/sales/${draft.saleId}/`);
        if (!mounted.current) return;
        setSavedSaleTotal(Number(sale.total_amount));
        setSavedSaleBranch(sale.branch);
        const payment = draft.paymentId ? { id: draft.paymentId } : await recoverPayment(draft.saleId);
        if (!mounted.current) return;
        if (payment) {
          writeDraft({ ...draft, paymentId: payment.id });
          if (draft.method === 'MANUAL_MPESA' && payment.status === 'COMPLETED') {
            finishManual(payment);
          } else {
            setOutcome({ status: 'awaiting', saleId: draft.saleId, paymentId: payment.id });
            pollPayment(payment.id, draft.saleId);
          }
        } else if (draft.method !== 'MANUAL_MPESA') {
          setOutcome({ status: 'failed', saleId: draft.saleId, message: 'Saved sale recovered. Check the merchant receipt or payment status before retrying; do not collect again.' });
        }
      } catch (error) {
        if (mounted.current) setOutcome({ status: 'stuck', saleId: draft.saleId, paymentId: draft.paymentId, message: apiError(error, 'Recovery unavailable. Do not start another sale for this basket.') });
      } finally {
        if (mounted.current) setBusy(false);
      }
    };
    resume();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // --- cart --------------------------------------------------------------
  const addProduct = useCallback((product, quantity = 1) => {
    const requestedQuantity = Number(quantity);
    const milli = Math.round(requestedQuantity * 1000);
    if (!Number.isSafeInteger(milli) || milli <= 0 || Math.abs(requestedQuantity * 1000 - milli) > 1e-8 ||
        (!product.unit_allows_fraction && !Number.isInteger(requestedQuantity))) {
      toast.error('Enter a valid quantity above zero.');
      return false;
    }
    const already = getQuantityFor(product.id);
    if (product.track_inventory) {
      const stock = Number(product.stock_level || 0);
      if (stock <= 0) {
        toast.error(`${product.name} is out of stock.`);
        return false;
      }
      if (Math.round(already * 1000) + milli > Math.round(stock * 1000)) {
        toast.error(`Only ${stock} of ${product.name} in stock.`);
        return false;
      }
    }
    if (product.is_active === false) return false;
    setLastScan(product.id);
    addToCart(product, requestedQuantity);
    return true;
  }, [addToCart, getQuantityFor]);

  const changeQuantity = (item, delta) => {
    const change = delta * (item.unit_allows_fraction ? 0.1 : 1);
    if (delta > 0 && item.track_inventory && Math.round((item.quantity + change) * 1000) > Math.round(Number(item.stock_level) * 1000)) {
      toast.error(`Only ${item.stock_level} of ${item.name} in stock.`);
      return;
    }
    updateQuantity(item.id, change);
  };

  const submitSearch = async () => {
    const term = searchTerm.trim();
    if (!term || !branchId || !me) return;
    scanQueue.current.push({ barcode: term, branch: branchId || undefined });
    setSearchTerm('');
    if (scanLock.current) return;
    scanLock.current = true;
    setScanning(true);
    setScanError('');
    try {
      while (scanQueue.current.length) {
        const params = scanQueue.current.shift();
        try {
          const { data } = await api.get('/products/search/', { params });
          if (mounted.current) addProduct({ ...data, registerBarcode: params.barcode }, data.scan_quantity ?? 1);
        } catch (error) {
          const message = error.response?.status === 404
            ? `Unknown barcode: ${params.barcode}. Check the label or ask a supervisor.`
            : apiError(error, 'Barcode lookup failed. Please scan again.');
          if (mounted.current) setScanError(message);
          toast.error(message);
        }
      }
    } finally {
      scanLock.current = false;
      if (mounted.current) setScanning(false);
      searchRef.current?.focus();
    }
  };

  // --- phone scanner -------------------------------------------------------
  // Incoming phone scans go through the exact lookup and cart path above
  // (submitSearch's `/products/search/` + addProduct), and are acknowledged
  // back to the phone once. While payment is open, a sale is saved, or the
  // till is busy, scans are rejected as locked — never held over into a
  // later sale. The server also expires unanswered events after 30s.

  const ackRemoteScan = useCallback(async (event, payload) => {
    try {
      await ackScanEvent(event.id, payload);
    } catch {
      // The ack can be lost with the connection; the server keeps the first
      // recorded outcome and expires anything still pending, so a lost ack
      // never becomes a second cart addition.
    }
  }, []);

  const processRemoteScan = useCallback(async (event) => {
    if (handledRemoteScans.current.has(event.id)) return;
    handledRemoteScans.current.add(event.id);
    if (stepRef.current !== 'sale' || busyRef.current || saleRef.current) {
      await ackRemoteScan(event, { outcome: 'REJECTED', reason: 'checkout_locked' });
      return;
    }
    // A USB/manual lookup may be finishing; give it a moment rather than
    // rejecting a good phone scan for racing it.
    for (let attempt = 0; attempt < 20 && scanLock.current; attempt += 1) {
      // eslint-disable-next-line no-await-in-loop
      await new Promise((resolve) => { setTimeout(resolve, 100); });
    }
    if (stepRef.current !== 'sale' || busyRef.current || saleRef.current || scanLock.current) {
      await ackRemoteScan(event, { outcome: 'REJECTED', reason: 'checkout_locked' });
      return;
    }
    let product;
    try {
      const { data } = await api.get('/products/search/', {
        params: { barcode: event.barcode, branch: branchRef.current || undefined },
      });
      product = data;
    } catch (error) {
      if (error?.response?.status === 404) {
        const message = `Unknown barcode: ${event.barcode}. Check the label or ask a supervisor.`;
        setScanError(message);
        toast.error(message);
        await ackRemoteScan(event, { outcome: 'NOT_FOUND', reason: 'unknown_barcode' });
      } else {
        await ackRemoteScan(event, { outcome: 'REJECTED', reason: 'lookup_failed' });
      }
      return;
    }
    const added = addProduct(
      { ...product, registerBarcode: event.barcode },
      product.scan_quantity ?? 1,
    );
    if (added) {
      await ackRemoteScan(event, { outcome: 'ADDED', product: product.id });
    } else {
      const outOfStock = product.track_inventory
        && Number(product.stock_level || 0) <= getQuantityFor(product.id);
      await ackRemoteScan(event, {
        outcome: 'REJECTED',
        reason: outOfStock ? 'out_of_stock' : 'invalid_quantity',
      });
    }
  }, [ackRemoteScan, addProduct, getQuantityFor]);

  const enqueueRemoteScan = useCallback((event) => {
    remoteScanChain.current = remoteScanChain
      .current.then(() => processRemoteScan(event))
      .catch(() => {});
  }, [processRemoteScan]);

  // Adopt an already-paired phone for this till/shift when the register
  // loads or the shift changes under it.
  useEffect(() => {
    if (!till || !session || !branchId) {
      setPhoneSession(null);
      return undefined;
    }
    let live = true;
    listScannerSessions({ till, cash_session: session })
      .then(({ data }) => {
        if (!live) return;
        setPhoneSession(rowsOf(data).find((row) => row.status === 'ACTIVE') || null);
      })
      .catch(() => {});
    return () => { live = false; };
  }, [till, session, branchId]);

  // Poll for scans addressed to this terminal binding, and notice when the
  // phone disconnects/revokes itself elsewhere.
  useEffect(() => {
    if (!phoneSession || !till || !session) return undefined;
    let live = true;
    let polling = false;
    const poll = async () => {
      if (polling || !live) return;
      polling = true;
      try {
        const { data } = await fetchPendingScans({ till, cash_session: session });
        if (live) rowsOf(data).forEach((event) => enqueueRemoteScan(event));
      } catch {
        // Transient: the next poll retries; expired events are dropped by
        // the server rather than replayed.
      } finally {
        polling = false;
      }
    };
    poll();
    const timer = setInterval(poll, 2000);
    const sessionTimer = setInterval(async () => {
      try {
        const { data } = await listScannerSessions({ till, cash_session: session });
        if (live) setPhoneSession(rowsOf(data).find((row) => row.status === 'ACTIVE') || null);
      } catch { /* keep the last known session until a poll succeeds */ }
    }, 10000);
    return () => {
      live = false;
      clearInterval(timer);
      clearInterval(sessionTimer);
    };
  }, [phoneSession, till, session, enqueueRemoteScan]);

  // --- checkout ----------------------------------------------------------
  const checkoutReady = () => {
    if (!me || !cart.length || scanLock.current || busy || saleRef.current) return;
    if (searchTerm.trim()) {
      toast.error('Add or clear the barcode before checkout.');
      focusScan();
      return;
    }
    if (needsShift || (station && (branchId !== station.branch || businessUnitId !== station.unit))) {
      toast.error('Open your shift at an available till before checkout.');
      return;
    }
    if (!branchId || businessUnitsError) {
      toast.error('Select a branch and load its departments before checkout.');
      return;
    }
    if (businessUnitsLoading) {
      toast.error('Loading this branch\'s departments. Please wait.');
      return;
    }
    if (businessUnits.length && !businessUnitId) {
      toast.error('Select the department for this sale first.');
      return;
    }
    return true;
  };

  const openReview = () => {
    if (!checkoutReady()) return;
    setStep('review');
  };

  const createSale = async (paymentMethod) => {
    if (!clientRef.current) clientRef.current = newClientReference();
    const payload = {
      client_reference: clientRef.current,
      payment_method: paymentMethod,
      ...(paymentMethod === 'CASH' ? { cash_received: cash.toFixed(2) } : {}),
      customer: null,
      branch: branchId || null,
      business_unit: businessUnitId || null,
      till: localStorage.getItem('pos.till.branch') === branchId ? (localStorage.getItem('pos.till') || null) : null,
      items: cart.map((item) => ({ product: item.id, quantity: item.quantity })),
    };
    const { data } = await api.post('/sales/', payload);
    return data;
  };

  /**
   * The sale could not reach the server — offline, or the answer was lost.
   * The cash is already in the drawer, so the basket goes on the offline
   * queue under the SAME client reference: if the request did reach the
   * server, the replay de-duplicates to that sale; if it did not, the
   * replay books it. Either way, one sale for the money taken.
   */
  const queueOfflineSale = () => {
    const reference = clientRef.current;
    enqueue({
      clientReference: reference,
      payload: {
        client_reference: reference,
        payment_method: 'CASH',
        cash_received: cash.toFixed(2),
        customer: null,
        branch: branchId || null,
        business_unit: businessUnitId || null,
        till: localStorage.getItem('pos.till.branch') === branchId ? (localStorage.getItem('pos.till') || null) : null,
        items: cart.map((item) => ({ product: item.id, quantity: item.quantity })),
      },
      snapshot: {
        total,
        lines: cart.map((item) => ({
          product: item.id,
          name: item.name,
          price: Number(item.price || 0),
          quantity: item.quantity,
        })),
        method: 'CASH',
        cashReceived: cash,
        change,
      },
      branch: branchId || null,
      queuedAt: Date.now(),
    });
    writeDraft(null);
    clientRef.current = null;
    saleRef.current = null;
    setOutcome({ status: 'queued', total, method: 'CASH', cashReceived: cash, change, reference });
    setStep('done');
    clearCart();
    setStatusMessage('');
  };

  const payCash = async () => {
    if (!cart.length || !canPayCash) return;
    if (saleRef.current || (outcome?.paymentId && outcome?.status !== 'paid')) {
      toast.error('This basket already has an M-Pesa payment. Void it first, or wait for it to resolve.');
      return;
    }
    setBusy(true);
    setStatusMessage('Recording the sale…');
    try {
      const sale = await createSale('CASH');
      writeDraft(null);
      clientRef.current = null;
      saleRef.current = null;
      setOutcome({
        status: 'paid',
        saleId: sale.id,
        saleNumber: sale.sale_number,
        total: Number(sale.total_amount || total),
        method: 'CASH',
        cashReceived: cash,
        change: Math.max(0, cash - Number(sale.total_amount || total)),
      });
      setStep('done');
      clearCart();
      setStatusMessage('');
    } catch (error) {
      if (!error?.response) {
        // No answer from the server at all: queue it, and if the connection
        // is back try to sync immediately (the outage may have been a blip).
        queueOfflineSale();
        return;
      }
      setStatusMessage('');
      toast.error(apiError(error, 'The cash sale could not be recorded.'));
    } finally {
      setBusy(false);
    }
  };

  /**
   * Find a payment this sale already has.
   *
   * Used when a push request fails after the sale was created: the request may
   * have reached the server (and Safaricom) even though the response did not
   * come back. Asking the server beats guessing, and beats starting a second
   * charge for the same basket.
   */
  const recoverPayment = async (saleId) => {
    if (!saleId) return null;
    try {
      const { data } = await api.get('/payments/', {
        params: { sale: saleId },
      });
      const payments = data?.results || [];
      return payments.find((payment) => payment.method === 'MPESA' && payment.status === 'COMPLETED')
        || payments.find((payment) => payment.method === 'MPESA' && payment.status === 'PENDING') || null;
    } catch {
      return null;
    }
  };

  const sendStkPush = async (saleId) => {
    let sale = saleId;
    if (!sale) {
      const created = await createSale('MPESA');
      sale = created.id;
      setSavedSaleTotal(Number(created.total_amount ?? total));
      // The sale exists on the server from here on. Remember it before the
      // push so a reload, or a retry, resumes this sale instead of creating a
      // second one and reserving the stock twice.
      saleRef.current = sale;
      writeDraft({ saleId: sale, startedAt: Date.now() });
    }

    const { data: payment } = await api.post('/payments/', {
      sale,
      method: 'MPESA',
      phone,
    });
    if (!payment?.id) throw new Error('The server did not return a payment reference.');

    saleRef.current = sale;
    clientRef.current = null;
    writeDraft({ saleId: sale, paymentId: payment.id, startedAt: Date.now() });
    setOutcome({ status: 'awaiting', saleId: sale, paymentId: payment.id });
    setStatusMessage('STK push sent. Ask the customer to enter their M-Pesa PIN.');
    pollPayment(payment.id, sale);
  };

  const payMpesa = async () => {
    if (method === 'MANUAL_MPESA') return;
    if (isLocalTill() || !navigator.onLine) {
      // An STK push is live money on a phone screen: it cannot be queued and
      // replayed later, because the replay would be a different charge at a
      // different moment. Cash, on the other hand, queues safely.
      toast.error('M-Pesa needs a live connection. Take cash instead — it will be recorded when the connection returns.');
      return;
    }
    const normalized = phone.replace(/\s+/g, '');
    if (!cart.length && !saleRef.current && !outcome?.saleId) return;
    if (!/^0(1|7)\d{8}$/.test(normalized)) {
      toast.error('Enter a valid Kenyan M-Pesa number, e.g. 0712345678.');
      return;
    }
    if (busy || outcome?.status === 'awaiting') return;

    setPhone(normalized);
    setBusy(true);
    setStatusMessage('Creating the sale and requesting the STK push…');
    const saleId = outcome?.saleId || saleRef.current || null;
    try {
      await sendStkPush(saleId);
    } catch (error) {
      setStatusMessage('');
      const message = !error?.response
        ? 'The connection dropped, and M-Pesa cannot be queued. When it returns, retry — if the sale was created it is picked up, not repeated.'
        : apiError(error, 'The M-Pesa request could not be started.');
      const existing = await recoverPayment(saleRef.current || saleId);
      if (existing) {
        // The push did reach the server: adopt it and keep watching rather
        // than telling the cashier it failed.
        saleRef.current = existing.sale;
        writeDraft({
          saleId: existing.sale,
          paymentId: existing.id,
          startedAt: Date.now(),
        });
        setOutcome({ status: 'awaiting', saleId: existing.sale, paymentId: existing.id });
        setStatusMessage('A request for this sale is already with M-Pesa. Watching it now.');
        pollPayment(existing.id, existing.sale);
        return;
      }
      // A sale that exists but has no payment is money not taken: the cashier
      // retries the push on the same sale instead of ringing the basket again.
      setOutcome({
        status: 'failed',
        saleId: saleRef.current || saleId || null,
        message,
      });
      toast.error(message);
    } finally {
      setBusy(false);
    }
  };

  const retryPayment = async () => {
    if (outcome?.status === 'stuck' && outcome?.paymentId && outcome?.saleId) {
      setOutcome({ status: 'awaiting', saleId: outcome.saleId, paymentId: outcome.paymentId });
      setStatusMessage('Checking the payment status again…');
      pollPayment(outcome.paymentId, outcome.saleId, MPESA_POLL_ATTEMPTS - 1);
      return;
    }
    if (outcome?.status === 'stuck' && outcome?.saleId) {
      setBusy(true);
      try {
        const { data: sale } = await api.get(`/sales/${outcome.saleId}/`);
        setSavedSaleTotal(Number(sale.total_amount));
        const payment = await recoverPayment(outcome.saleId);
        if (payment) {
          writeDraft({ saleId: outcome.saleId, paymentId: payment.id });
          setOutcome({ status: 'awaiting', saleId: outcome.saleId, paymentId: payment.id });
          pollPayment(payment.id, outcome.saleId);
        } else {
          setOutcome({ status: 'failed', saleId: outcome.saleId, message: 'No live payment found. Reconcile any reported debit before requesting a new push.' });
        }
      } catch (error) {
        toast.error(apiError(error, 'Status recovery is still unavailable. No new push was sent.'));
      } finally { setBusy(false); }
      return;
    }
    payMpesa();
  };

  const voidSale = async () => {
    const saleId = outcome?.saleId || saleRef.current;
    if (!saleId) {
      resetSale();
      return;
    }
    if (!me?.is_superuser && !me?.permissions?.includes('sales.refund')) { toast.error('A supervisor with refund permission must review this sale.'); return; }
    if (!window.confirm('Cancel this sale ONLY if no money was received and no payment is uncertain? Any reserved stock is returned and the sale is marked voided.')) return;
    try {
      await api.post(`/sales/${saleId}/void/`, { reason: 'Cancelled at the till' });
      toast.success('Sale voided.');
      resetSale();
    } catch (error) {
      toast.error(apiError(error, 'The sale could not be voided. A supervisor may be required.'));
    }
  };

  const discoverReceiptPrinters = async () => {
    setPrinterDiscoveryBusy(true);
    setReceiptStage('idle');
    setReceiptError('');
    try {
      if (!qz.websocket.isActive()) await qz.websocket.connect();
      const printers = await qz.printers.find();
      setPrinterNames(printers);
      setSelectedPrinter((current) => current && printers.includes(current) ? current : (printers[0] || ''));
      if (!printers.length) toast.error('No printers found. Connect the USB printer, install its OS driver, then try again.');
      else toast.success(`Found ${printers.length} printer${printers.length === 1 ? '' : 's'}.`);
    } catch (error) {
      const message = error?.message || 'Could not connect to the local print service. Install and open QZ Tray on this till, then retry.';
      setReceiptError(message);
      setReceiptStage('error');
      toast.error(message);
    } finally {
      setPrinterDiscoveryBusy(false);
    }
  };

  const printReceipt = async () => {
    if (!outcome?.saleId || printerDiscoveryBusy || receiptStage === 'processing' || receiptStage === 'printing') return;
    if (!selectedPrinter) {
      toast.error('Connect the local print service and select a printer first.');
      return;
    }
    setReceiptError('');
    setReceiptStage('processing');
    try {
      const { data: receiptHtml } = await api.get(`/sales/${outcome.saleId}/receipt/?paper=${paper}`, { responseType: 'text' });
      if (typeof receiptHtml !== 'string' || !receiptHtml.trim()) throw new Error('The receipt service returned an empty receipt.');
      if (!qz.websocket.isActive()) await qz.websocket.connect();
      const config = qz.configs.create(selectedPrinter, { units: 'mm', size: { width: paper === '58mm' ? 58 : 80, height: 200 }, margins: 0 });
      setReceiptStage('printing');
      await qz.print(config, [{ type: 'pixel', format: 'html', flavor: 'plain', data: receiptHtml }]);
      setReceiptStage('ready');
      toast.success(`Receipt sent to ${selectedPrinter}.`);
    } catch (error) {
      const message = error?.message || apiError(error, 'Direct printing failed. Check QZ Tray, the selected printer and its driver.');
      setReceiptError(message);
      setReceiptStage('error');
      toast.error(message);
    }
  };

  const showPayment = () => {
    if (step !== 'payment') paymentOrigin.current = step;
    setStep('payment');
  };

  const leavePayment = () => {
    if (busy) return;
    if (saleRef.current) {
      toast.error('Resolve or void this saved sale first.');
      return;
    }
    stopPolling();
    setPhone('');
    setStep(paymentOrigin.current);
  };

  const enterCash = () => {
    if (scanLock.current || busy) return;
    if (saleRef.current || (outcome?.paymentId && outcome?.status !== 'paid')) {
      toast.error('Finish or void the M-Pesa payment for this basket first.');
      return;
    }
    setChoice('CASH');
    setMethod('CASH');
    setStatusMessage('');
    setOutcome(null);
    showPayment();
    setTimeout(() => document.getElementById('cash-received')?.focus(), 50);
  };

  const enterMpesa = () => {
    if (isLocalTill()) return enterManual();
    if (scanLock.current || busy) return;
    if (saleRef.current || (outcome?.paymentId && outcome?.status !== 'paid')) {
      setStep('payment');
      return;
    }
    setChoice('MPESA');
    setMethod('MPESA');
    setStatusMessage('');
    setOutcome(null);
    showPayment();
    setTimeout(() => document.getElementById('mpesa-phone')?.focus(), 50);
  };

  const enterManual = () => {
    if (!manualAvailable || busy || scanLock.current || (saleRef.current && method !== 'MANUAL_MPESA' && outcome?.status !== 'failed')) return;
    setChoice('MANUAL_MPESA');
    setMethod('MANUAL_MPESA');
    setPhone('');
    setStatusMessage('');
    showPayment();
    if (!saleRef.current && cart.length && online) prepareManualSale();
  };

  const prepareManualSale = async () => {
    if (busy || preparingManual.current || saleRef.current || !cart.length || !manualAvailable || !online) return;
    if (localStorage.getItem('pos.till.branch') !== branchId || !localStorage.getItem('pos.till')) {
      toast.error('Open your own till shift before collecting payment.');
      return;
    }
    preparingManual.current = true;
    setBusy(true);
    try {
      const sale = await createSale('MPESA');
      saleRef.current = sale.id;
      setSavedSaleTotal(Number(sale.total_amount ?? total));
      setSavedSaleBranch(sale.branch || branchId);
      writeDraft({ saleId: sale.id, method: 'MANUAL_MPESA', clientReference: clientRef.current, startedAt: Date.now() });
      setOutcome(null);
    } catch (error) {
      toast.error(apiError(error, 'Sale preparation unavailable. Retry before collecting any payment.'));
    } finally {
      preparingManual.current = false;
      setBusy(false);
    }
  };

  const finishManual = (payment) => {
    writeDraft(null);
    clientRef.current = null;
    saleRef.current = null;
    setOutcome({
      status: 'paid', saleId: payment.sale, saleNumber: payment.sale_number,
      total: Number(payment.amount), method: 'MANUAL_MPESA', reference: payment.provider_reference,
    });
    setStatusMessage('');
    clearCart();
    setStep('done');
  };

  const beginCheckout = () => {
    if (!checkoutReady()) return;
    if (choice === 'MPESA') enterMpesa();
    else if (choice === 'MANUAL_MPESA') enterManual();
    else enterCash();
  };

  const replaceCart = items => {
    resetSale();
    if (items.length) usePOSStore.getState().resumeCart(items);
  };

  // --- keyboard ----------------------------------------------------------
  useEffect(() => {
    const onKeyDown = (event) => {
      if (!showShortcuts && event.target?.closest?.('dialog')?.tagName === 'DIALOG') return;
      if (showShortcuts && !['F1', 'Escape'].includes(event.key)) return;
      if (event.repeat && ['F2', 'F3', 'F4', 'F8', 'Enter'].includes(event.key)) {
        event.preventDefault();
        return;
      }
      if (busy && ['F2', 'F3', 'F4', 'F8', 'Escape'].includes(event.key)) {
        event.preventDefault();
        return;
      }
      if (event.key === 'F1') {
        event.preventDefault();
        setShowShortcuts((open) => !open);
        return;
      }
      if (event.key === 'F2') {
        event.preventDefault();
        if (saleRef.current) { toast.error('Resolve or void the saved M-Pesa sale before scanning again.'); return; }
        if (step === 'done') { resetSale(); return; }
        setStep('sale');
        searchRef.current?.focus();
        searchRef.current?.select();
        return;
      }
      if (event.key === 'Escape') {
        if (showShortcuts) { setShowShortcuts(false); return; }
        if (isTypingTarget(event.target) && step === 'sale') { setSearchTerm(''); return; }
        if (step === 'review') { setStep('sale'); return; }
        if (step === 'payment') leavePayment();
        return;
      }
      if (isTypingTarget(event.target) && !event.key.startsWith('F')) return;

      if (step === 'sale' || step === 'review') {
        if (event.key === 'F3') { event.preventDefault(); if (checkoutReady()) enterCash(); }
        if (event.key === 'F4') { event.preventDefault(); if (checkoutReady()) enterMpesa(); }
        if (event.key === 'F8' && step === 'sale' && cart.length) { event.preventDefault(); beginCheckout(); }
      } else if (step === 'payment') {
        if (event.key === 'F8') {
          event.preventDefault();
          if (method === 'CASH') payCash();
          else if (method === 'MANUAL_MPESA') {
            if (saleRef.current) manualSubmit.current?.();
            else prepareManualSale();
          } else if (method === 'MPESA' && outcome?.status !== 'awaiting') {
            if (['failed', 'stuck'].includes(outcome?.status)) retryPayment();
            else payMpesa();
          }
        }
        if (event.key === 'F3' && method !== 'CASH') { event.preventDefault(); enterCash(); }
        if (event.key === 'F4' && method !== 'MPESA') { event.preventDefault(); enterMpesa(); }
      } else if (step === 'done') {
        if (event.key === 'F8') { event.preventDefault(); printReceipt(); }
        if (event.key === 'Enter' && !event.target?.closest?.('button, a, summary')) { event.preventDefault(); resetSale(); }
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, cart, choice, searchTerm, method, outcome, showShortcuts, cashReceived, cash, total, busy, phone,
    me, branchId, businessUnitId, businessUnits.length, businessUnitsLoading, businessUnitsError, needsShift,
    selectedPrinter, paper, receiptStage, printerDiscoveryBusy]);

  useEffect(() => {
    if (step === 'sale' && branchId && me) searchRef.current?.focus();
  }, [step, branchId, me]);

  useEffect(() => {
    if (!scanning && lastScan != null && cartList.current) cartList.current.scrollTop = 0;
  }, [lastScan, scanning]);

  const branchOptions = useMemo(() => {
    const allowed = me?.branch_ids || [];
    const list = branches.filter((branch) => !allowed.length || allowed.includes(branch.id));
    return list;
  }, [branches, me]);

  const busyLabel = outcome?.status === 'awaiting' ? 'Waiting for M-Pesa…' : 'Working…';
  const selectedBusinessUnit = businessUnits.find((unit) => unit.id === businessUnitId);

  // --- screens -----------------------------------------------------------
  if (step === 'done' && outcome) {
    if (outcome.status === 'queued') {
      return (
        <div className="page-shell !max-w-3xl">
          <Shortcuts open={showShortcuts} onClose={() => setShowShortcuts(false)} />
          <OfflineBanner
            online={online}
            queued={queued}
            conflicts={conflicts}
            history={history}
            corruptWarning={corruptWarning}
            onRetry={retryConflict}
            busy={busy}
          />
          <section className="panel mt-6 overflow-hidden">
            <div className="border-b border-amber-900/40 bg-amber-500/10 px-6 py-5 text-center">
              <CloudOff className="mx-auto mb-2 text-amber-800" size={34} />
              <h1 className="text-xl font-black text-slate-900">Saved on this till</h1>
              <p className="mt-2 text-sm text-amber-800">
                The server did not confirm this sale. Keep this till’s browser data intact.
                ZenPOS will retry with reference{' '}
                <span className="font-mono">{String(outcome.reference || '').slice(0, 8)}</span> —
                when the connection returns. Check the offline queue before closing the shift.
              </p>
            </div>
            <dl className="grid gap-4 p-6 sm:grid-cols-2">
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <dt className="text-xs uppercase tracking-wider text-slate-500">Total</dt>
                <dd className="mt-1 text-2xl font-black text-slate-900">KES {money(outcome.total)}</dd>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <dt className="text-xs uppercase tracking-wider text-slate-500">Change due</dt>
                <dd className="mt-1 text-2xl font-black text-slate-900">KES {money(outcome.change ?? 0)}</dd>
              </div>
            </dl>
            <div className="flex flex-col gap-3 border-t border-slate-200 p-6 sm:flex-row">
              <button className="btn-primary flex-1" onClick={resetSale}>
                New sale <kbd className="kbd kbd--dark">Enter</kbd>
              </button>
            </div>
          </section>
        </div>
      );
    }
    const printing = receiptStage === 'processing' || receiptStage === 'printing';
    return (
      <div className="page-shell reg-complete !max-w-[1080px]">
        <Shortcuts open={showShortcuts} onClose={() => setShowShortcuts(false)} />
        <div className="grid items-start gap-4 min-[900px]:grid-cols-2">
          <div className="contents min-[900px]:flex min-[900px]:min-w-0 min-[900px]:flex-col min-[900px]:gap-4">
            <section className="panel min-w-0 overflow-hidden" aria-labelledby="sale-completed">
              <div className="flex items-center gap-3 border-b border-emerald-100 bg-emerald-50 px-5 py-4">
                <CheckCircle2 className="shrink-0 text-emerald-700" size={28} />
                <div className="min-w-0">
                  <h1 id="sale-completed" className="text-xl font-black text-emerald-950">Sale completed</h1>
                  <p className="break-words text-sm text-emerald-800">{outcome.saleNumber}</p>
                  {outcome.method === 'MANUAL_MPESA' && <p className="text-sm">Manual M-Pesa · staff-confirmed</p>}
                </div>
              </div>
              <div className="p-4 sm:p-5">
                <dl className="space-y-2 text-sm tabular-nums">
                  <div className="flex flex-wrap justify-between gap-1">
                    <dt>Total</dt><dd className="font-bold">KES {money(outcome.total)}</dd>
                  </div>
                  {outcome.method === 'CASH' && (
                    <div className="flex flex-wrap justify-between gap-1">
                      <dt>Cash received</dt><dd className="font-bold">KES {money(outcome.cashReceived)}</dd>
                    </div>
                  )}
                  <div className="flex flex-wrap items-baseline justify-between gap-1 border-t border-dashed border-stone-300 pt-3">
                    <dt className="text-base font-bold">{outcome.method === 'CASH' ? 'Change due' : 'M-Pesa reference'}</dt>
                    <dd className="text-2xl font-black tracking-tight [overflow-wrap:anywhere]">
                      {outcome.method === 'CASH' ? `KES ${money(outcome.change ?? 0)}` : (outcome.reference || 'Confirmed')}
                    </dd>
                  </div>
                </dl>
                <button className="btn-primary mt-4 w-full !text-[#171715]" onClick={resetSale}>
                  New sale <kbd className="rounded border border-black/25 px-1.5 py-0.5 text-xs">Enter</kbd>
                </button>
              </div>
            </section>

            <section className="panel order-last min-w-0 p-4 sm:p-5" aria-label="Direct printing">
              <div className="mb-3 flex items-center gap-2">
                <Printer className="text-orange-700" size={18} />
                <label className="panel-title" htmlFor="receipt-printer-select">USB receipt printer</label>
                <span className="ml-auto rounded-full bg-stone-100 px-2 py-1 text-xs font-semibold">{paper === '58mm' ? '58 mm' : '80 mm'}</span>
              </div>
              <div className="flex flex-wrap gap-2">
                <select id="receipt-printer-select" className="input min-w-0 flex-[1_1_11rem] truncate !px-3 !py-2.5" value={selectedPrinter}
                  disabled={printing || printerDiscoveryBusy} onChange={(event) => setSelectedPrinter(event.target.value)}>
                  <option value="">Select a printer…</option>
                  {printerNames.map((name) => <option key={name} value={name}>{name}</option>)}
                </select>
                <button className="btn-secondary grow !py-2" onClick={discoverReceiptPrinters} disabled={printerDiscoveryBusy || printing}>
                  {printerDiscoveryBusy ? 'Searching…' : 'Find printers'}
                </button>
              </div>
              <p className="mt-2 text-xs text-stone-600">Install the printer on this till and open QZ Tray for USB printing.</p>
              <button className="btn-secondary mt-3 w-full !py-2.5" onClick={printReceipt} disabled={!selectedPrinter || printerDiscoveryBusy || printing}>
                Print receipt directly <kbd className="kbd">F8</kbd>
              </button>
              {receiptStage !== 'idle' && (
                <ReceiptPrinter stage={receiptStage} message={receiptError} total={outcome.total} saleNumber={outcome.saleNumber} method={outcome.method} reference={outcome.reference} />
              )}
            </section>
          </div>

          {outcome.saleId && <SaleReceipt saleId={outcome.saleId} paper={paper} onPaperChange={setPaper} />}
        </div>
      </div>
    );
  }

  if (step === 'review') {
    return (
      <div className="page-shell !max-w-5xl">
        <Shortcuts open={showShortcuts} onClose={() => setShowShortcuts(false)} />
        <OfflineBanner
          online={online}
          queued={queued}
          conflicts={conflicts}
          history={history}
          corruptWarning={corruptWarning}
          onRetry={retryConflict}
          busy={busy}
        />
        <div className="mb-5 flex items-start justify-between gap-4">
          <div>
            <h1 className="page-title">Review sale</h1>
            <p className="page-subtitle">{lineCount} sale line{lineCount === 1 ? '' : 's'} · confirm before taking payment.</p>
          </div>
          <button className="btn-secondary" onClick={() => setStep('sale')}>
            <ChevronLeft size={16} /> Back <kbd className="kbd kbd--dark">Esc</kbd>
          </button>
        </div>

        <section className="panel overflow-hidden">
          <div className="border-b border-slate-200 p-4 text-center">
            <h2 className="font-bold">Checkout preview · {me?.organization_name || 'ZenPOS'}</h2>
            <p className="text-sm text-slate-600">Cashier: {me?.username || 'Current cashier'} · {new Date().toLocaleString('en-KE')}</p>
            <p className="text-xs text-slate-600">Unpaid preview — receipt number assigned when saved</p>
            {selectedBusinessUnit && (
              <p className="mt-1 text-xs font-semibold text-amber-900">Department: {selectedBusinessUnit.name}</p>
            )}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs font-bold uppercase tracking-wide text-slate-700">
                <tr>
                  <th className="p-4">Barcode</th>
                  <th className="p-4">Product</th>
                  <th className="p-4 text-right">Unit</th>
                  <th className="p-4 text-right">Qty</th>
                  <th className="p-4 text-right">Line total</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {cart.map((item, index) => (
                  <tr key={item.id} className={index % 2 === 0 ? "bg-white" : "bg-slate-50"}>
                    <td className="p-4 font-mono text-xs font-semibold text-slate-700">{item.barcodes?.find((code) => code.is_primary)?.barcode || item.barcodes?.[0]?.barcode || '—'}</td>
                    <td className="p-4 font-semibold text-slate-900">{item.name}</td>
                    <td className="p-4 text-right font-medium text-slate-900">KES {money(item.price)}</td>
                    <td className="p-4 text-right font-semibold text-slate-900">{item.quantity}</td>
                    <td className="p-4 text-right font-bold text-amber-900">
                      KES {money(getLineTotal(item))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="border-t border-slate-200 bg-slate-50 p-6">
            <dl className="mb-5 space-y-2 rounded-xl border border-slate-300 bg-white p-4 text-sm">
              <div className="flex justify-between gap-4 text-slate-900">
                <dt className="font-semibold">Subtotal (before tax)</dt><dd className="font-bold tabular-nums text-slate-900">KES {money(subtotal)}</dd>
              </div>
              <div className="flex justify-between gap-4 text-slate-900">
                <dt className="font-semibold">Discount</dt><dd className="font-bold tabular-nums text-slate-900">KES 0.00</dd>
              </div>
              <div className="flex justify-between gap-4 text-slate-900">
                <dt className="font-semibold">VAT / tax</dt><dd className="font-bold tabular-nums text-slate-900">KES {money(taxTotal)}</dd>
              </div>
            </dl>
            <div className="flex items-end justify-between gap-4">
              <span className="text-sm font-bold uppercase tracking-wide text-slate-700">Amount due</span>
              <strong className="text-4xl font-black text-amber-900">KES {money(total)}</strong>
            </div>
            <div className="mt-6 grid gap-3 sm:grid-cols-2">
              <button className="payment-choice" onClick={enterCash}>
                <Wallet size={22} className="text-blue-400" />
                <span>
                  <b>Cash</b>
                  <small>Enter the cash received and see the change.</small>
                </span>
                <kbd className="kbd">F3</kbd>
              </button>
              {!isLocalTill() && <button className="payment-choice" onClick={enterMpesa}>
                <Smartphone size={22} className="text-amber-800" />
                <span>
                  <b>M-Pesa</b>
                  <small>Send an STK push to the customer's phone.</small>
                </span>
                <kbd className="kbd">F4</kbd>
              </button>}
              {manualAvailable && <button className="payment-choice" onClick={enterManual}>
                <Smartphone size={22} className="text-emerald-700" />
                <span><b>Manual M-Pesa</b><small>Record payment received on the merchant device.</small></span>
              </button>}
            </div>
          </div>
        </section>
      </div>
    );
  }

  if (step === 'payment') {
    const awaiting = outcome?.status === 'awaiting';
    const failed = outcome?.status === 'failed';
    const stuck = outcome?.status === 'stuck';
    return (
      <div className="page-shell reg-payment !max-w-2xl">
        <Shortcuts open={showShortcuts} onClose={() => setShowShortcuts(false)} />
        <OfflineBanner
          online={online}
          queued={queued}
          conflicts={conflicts}
          history={history}
          corruptWarning={corruptWarning}
          onRetry={retryConflict}
          busy={busy}
        />
        <div className="mb-5 flex items-start justify-between gap-4">
          <div>
            <h1 className="page-title">{method === 'MANUAL_MPESA' ? 'Manual M-Pesa' : method === 'MPESA' ? 'M-Pesa payment' : 'Cash payment'}</h1>
            <p className="page-subtitle">Amount due KES {money(total)}</p>
          </div>
          {(awaiting || (method === 'MANUAL_MPESA' && saleRef.current)) && (me?.is_superuser || me?.permissions?.includes('sales.refund')) ? (
            <button className="btn-secondary" onClick={voidSale} disabled={busy}>
              <X size={16} /> Cancel &amp; void
            </button>
          ) : (
            <button className="btn-secondary" onClick={leavePayment} disabled={busy}>
              <ChevronLeft size={16} /> Back
            </button>
          )}
        </div>

        <div className="reg-payment-methods mb-4 grid grid-cols-2 gap-3">
          <button className={`method-tab ${method === 'CASH' ? 'method-tab--active' : ''}`} onClick={enterCash}>
            <Wallet size={17} /> Cash <kbd className="kbd">F3</kbd>
          </button>
          {!isLocalTill() && <button className={`method-tab ${method === 'MPESA' ? 'method-tab--active' : ''}`} onClick={enterMpesa}>
            <Smartphone size={17} /> M-Pesa <kbd className="kbd">F4</kbd>
          </button>}
          {manualAvailable && <button className={`method-tab ${method === 'MANUAL_MPESA' ? 'method-tab--active' : ''}`} onClick={enterManual}>
            <Smartphone size={17} /> Manual M-Pesa
          </button>}
        </div>

        {statusMessage && (
          <div className="mb-4 flex items-start gap-3 rounded-xl border border-blue-900/50 bg-blue-500/10 px-4 py-3 text-sm text-blue-800">
            <RefreshCw size={16} className={awaiting ? 'mt-0.5 animate-spin' : 'mt-0.5'} />
            <span>{statusMessage}</span>
          </div>
        )}

        {(failed || stuck) && (
          <div className="mb-4 flex items-start gap-3 rounded-xl border border-amber-900/50 bg-amber-500/10 px-4 py-3 text-sm text-amber-900">
            <AlertTriangle size={16} className="mt-0.5 shrink-0" />
            <div>
              <p>{outcome.message}</p>
              {stuck && <p className="mt-1 text-xs text-amber-800">The sale stays on hold; stock remains reserved until it is confirmed or voided.</p>}
            </div>
          </div>
        )}

        <section className="panel p-6">
          {method === 'MANUAL_MPESA' ? (
            saleRef.current && savedSaleTotal !== null && (savedSaleBranch || branchId) ? (
              awaiting ? <button className="btn-secondary" onClick={retryPayment}>Check existing payment</button> :
                <ManualMpesaPayment key={saleRef.current} branch={savedSaleBranch || branchId} saleId={saleRef.current}
                  total={savedSaleTotal} disabled={busy || !online} submitRef={manualSubmit}
                  onBusy={setBusy} onConfirmed={finishManual} />
            ) : saleRef.current ? (
              <button className="btn-secondary" disabled={busy} onClick={() => window.location.reload()}>Reload saved sale before collecting</button>
            ) : (
              <><p className="mb-4 text-sm">Preparing the sale to confirm the total. No M-Pesa prompt is sent.</p>
              <button className="btn-primary w-full" disabled={busy || !online || !manualAvailable}
                onClick={prepareManualSale}>{busy ? 'Preparing…' : 'Retry preparation'}</button></>
            )
          ) : method === 'CASH' ? (
            <>
              <label className="text-xs font-semibold text-slate-600" htmlFor="cash-received">Cash received</label>
              <input
                id="cash-received"
                step="0.01"
                type="number"
                min="0"
                inputMode="decimal"
                className="input mt-2 h-14 text-xl"
                value={cashReceived}
                disabled={busy}
                onChange={(event) => setCashReceived(event.target.value)}
                onKeyDown={(event) => { if (event.key === 'Enter' && !event.repeat && canPayCash) payCash(); }}
                placeholder="0.00"
              />
              <div className="mt-3 flex flex-wrap gap-2">
                {[50, 100, 200, 500, 1000].map((note) => (
                  <button key={note} className="btn-secondary !py-2" onClick={() => setCashReceived((previous) => ((Math.round(Number(previous || 0) * 100) + note * 100) / 100).toFixed(2))} disabled={busy || Boolean(cashReceived && !validCash)}>
                    +{note}
                  </button>
                ))}
                <button className="btn-secondary !py-2" onClick={() => setCashReceived(String(total))} disabled={busy}>
                  Exact
                </button>
              </div>
              <div className="my-4 border-y border-slate-200 py-3 text-center">
                <span className="text-xs uppercase tracking-wider text-slate-500">Change</span>
                <div className={validCash && cash >= total ? 'text-4xl font-black text-amber-800' : 'text-4xl font-black text-red-700'}>
                  KES {money(change)}
                </div>
                {cashReceived && !validCash && <p role="alert" className="mt-2 text-sm text-red-700">Enter a positive amount with at most two decimal places.</p>}
                {cashShort && validCash && <p className="mt-2 text-xs text-red-700">Cash received is less than the amount due.</p>}
              </div>
              <button
                className="btn-primary w-full !py-4"
                disabled={!canPayCash}
                onClick={payCash}
              >
                {busy ? busyLabel : 'Complete cash sale'} <kbd className="kbd kbd--dark">F8</kbd>
              </button>
            </>
          ) : (
            <>
              <label className="text-xs font-semibold text-slate-600" htmlFor="mpesa-phone">Customer M-Pesa number</label>
              <input
                id="mpesa-phone"
                className="input mt-2 h-14 text-xl"
                value={phone}
                disabled={busy || awaiting}
                onChange={(event) => setPhone(event.target.value)}
                onKeyDown={(event) => { if (event.key === 'Enter' && !event.repeat) payMpesa(); }}
                placeholder="0712345678"
                inputMode="tel"
              />
              <div className="my-6 rounded-xl border border-slate-200 bg-white p-5 text-center">
                {awaiting ? (
                  <>
                    <RefreshCw className="mx-auto mb-3 animate-spin text-amber-800" size={30} />
                    <p className="font-semibold text-slate-900">Waiting for the customer to confirm</p>
                    <p className="mt-1 text-sm text-slate-500">Ask them to enter their M-Pesa PIN. This screen updates by itself.</p>
                  </>
                ) : (
                  <>
                    <Smartphone className="mx-auto mb-3 text-amber-800" size={30} />
                    <p className="font-semibold text-slate-900">An STK push will be sent to this number</p>
                    <p className="mt-1 text-sm text-slate-500">The sale is only completed once Safaricom confirms the payment.</p>
                  </>
                )}
              </div>
              <div className="flex flex-col gap-3 sm:flex-row">
                <button
                  className="btn-primary flex-1 !bg-emerald-600 hover:!bg-emerald-500 !py-4"
                  disabled={busy && !failed && !stuck}
                  onClick={failed || stuck ? retryPayment : payMpesa}
                >
                  {awaiting ? 'Waiting…' : failed || stuck ? 'Check again' : 'Send STK push'} <kbd className="kbd kbd--dark">F8</kbd>
                </button>
                {(failed || stuck) && (me?.is_superuser || me?.permissions?.includes('sales.refund')) && (
                  <button className="btn-secondary" onClick={voidSale}>
                    Void sale
                  </button>
                )}
              </div>
              {(failed || stuck) && (
                <p className="mt-3 text-xs text-slate-500">
                  Retrying asks Safaricom again for the same sale. A new push is blocked until the backend has resolved the previous request.
                </p>
              )}
            </>
          )}
        </section>
      </div>
    );
  }

  const selectedBranch = branchOptions.find(branch => branch.id === branchId);
  const incomplete = !me || !branchId || businessUnitsLoading || Boolean(businessUnitsError)
    || ((station || businessUnits.length > 0) && !businessUnitId);
  const locked = busy || scanning || Boolean(saleRef.current);
  const blocked = incomplete || Boolean(needsShift) || locked || Boolean(searchTerm.trim());
  const key = !incomplete && !needsShift
    ? heldKey(me, branchId, businessUnitId, till, session) : null;
  const items = cart.some(item => item.unit_allows_fraction) ? null
    : cart.reduce((count, item) => count + item.quantity, 0);
  const sortedCart = lastScan == null ? cart : [
    ...cart.filter(item => item.id === lastScan), ...cart.filter(item => item.id !== lastScan),
  ];

  return (
    <div className="reg-page">
      <Shortcuts open={showShortcuts} onClose={() => setShowShortcuts(false)} />
      <PhoneScannerModal
        open={showPhoneScanner}
        onClose={() => { setShowPhoneScanner(false); focusScan(); }}
        branchId={branchId}
        tillId={till}
        cashSessionId={session}
        onSessionChange={setPhoneSession}
      />
      <OfflineBanner online={online} queued={queued} conflicts={conflicts} history={history}
        corruptWarning={corruptWarning} onRetry={retryConflict} busy={busy} />

      <div className="reg-title">
        <h1>Current sale</h1>
        <div className="reg-location">
          <Store size={18} aria-hidden="true" />
          {station ? (
            <>
              <span>{selectedBranch?.name || verifiedTill?.branch_name || 'Assigned branch'}</span>
              <span>{station.unitName || selectedBusinessUnit?.name}</span>
            </>
          ) : (
            <>
              <select id="pos-branch" aria-label="Branch" value={branchId}
                disabled={!me || !branchOptions.length || cart.length > 0 || scanning}
                onChange={event => setBranchId(event.target.value)}>
                <option value="">Select branch…</option>
                {branchOptions.map(branch => <option key={branch.id} value={branch.id}>{branch.name}</option>)}
              </select>
              <select id="pos-business-unit" aria-label="Department" value={businessUnitId}
                disabled={!branchId || scanning || businessUnitsLoading || Boolean(saleRef.current)}
                onChange={event => { setBusinessUnitId(event.target.value); focusScan(); }}>
                <option value="">{businessUnitsLoading ? 'Loading…' : 'Select department…'}</option>
                {businessUnits.map(unit => <option key={unit.id} value={unit.id}>{unit.name}</option>)}
              </select>
            </>
          )}
          {shift.name && <span>{shift.name}</span>}
        </div>
        <button type="button" className="reg-outline reg-shortcuts" aria-label="Keyboard shortcuts"
          onClick={() => setShowShortcuts(true)}>
          <Keyboard size={19} /><span>Shortcuts</span><kbd>F1</kbd>
        </button>
      </div>
      {profileError && <p className="reg-warning" role="alert">Could not load your cashier details. Check your connection and reload the register.</p>}
      {me && !branchId && <p className="reg-warning">{branchOptions.length ? 'Select a branch to start scanning.' : 'No branch selected. Check your branch access.'}</p>}
      {businessUnitsError && <p className="reg-warning" role="alert">{businessUnitsError}</p>}
      {me && branchId && !businessUnitsLoading && !businessUnitsError && !businessUnits.length && (
        <p className="reg-warning">No active departments returned for this branch.</p>
      )}
      {!station && businessUnits.length > 1 && !businessUnitId && <p className="reg-warning">Choose a department before checkout.</p>}
      {needsShift && <p className="reg-warning">Open your shift at an available till before checkout.</p>}

      <div className="reg-work">
        <section className="reg-cart" aria-label="Current cart">
          <div className="reg-scan">
            <label htmlFor="pos-barcode">
              <ScanBarcode size={26} aria-hidden="true" />
              <input id="pos-barcode" ref={searchRef} placeholder="Scan or enter barcode"
                disabled={!me || !branchId} value={searchTerm} onChange={event => setSearchTerm(event.target.value)}
                onKeyDown={event => {
                  if (event.key !== 'Enter') return;
                  event.preventDefault();
                  if (event.repeat) return;
                  if (searchTerm.trim()) submitSearch();
                  else if (cart.length) openReview();
                }}
                aria-label="Scan product barcode" autoComplete="off" spellCheck={false} />
              <kbd>F2</kbd>
            </label>
            <button type="button" onClick={submitSearch} aria-label="Add scanned barcode"
              disabled={!branchId || !searchTerm.trim()}>
              <Plus size={18} />Add item
            </button>
            <button type="button" className="reg-phone-scanner" onClick={() => setShowPhoneScanner(true)}
              aria-label="Connect phone scanner"
              title={phoneSession ? `Phone connected${phoneSession.device_label ? `: ${phoneSession.device_label}` : ''}` : 'Connect a phone as a barcode scanner'}>
              <Smartphone size={18} /><span>Phone scanner</span>
              {phoneSession && <span className="reg-phone-scanner-dot" aria-label="Phone connected" />}
            </button>
          </div>
          {scanError && <p className="reg-warning" role="alert">{scanError}</p>}
          {scanning && <p className="sr-only" role="status">Looking up barcode…</p>}
          {!cart.length ? (
            <div className="reg-empty">
              <div><ShoppingBag size={42} strokeWidth={1.6} /></div>
              <h2>Ready for the first item</h2>
              <p>Scan a barcode or type it above and press Enter.</p>
            </div>
          ) : (
            <>
              <div className="reg-row reg-columns" aria-hidden="true">
                <span>Product</span><span>Unit price</span><span>Quantity</span><span>Amount</span>
              </div>
              <ul ref={cartList} aria-label="Transaction items" className="reg-lines">
                {sortedCart.map(item => (
                  <li key={item.id} className="reg-row" data-latest={item.id === lastScan}>
                    <div className="reg-product">
                      <Package size={22} strokeWidth={1.6} aria-hidden="true" />
                      <div>
                        <strong>{item.name}</strong>{item.id === lastScan && <em>Last scan</em>}
                        <small>{item.unit_abbreviation || 'Each'} · {item.registerBarcode || item.sku}
                          <span> · KES {money(item.price)}</span>
                        </small>
                      </div>
                    </div>
                    <span>{money(item.price)}</span>
                    <div className="reg-quantity">
                      <button disabled={item.quantity <= (item.unit_allows_fraction ? 0.001 : 1)}
                        onClick={() => { changeQuantity(item, -1); focusScan(); }}
                        aria-label={`Decrease quantity of ${item.name}`}><Minus size={16} /></button>
                      <input type="number" min={item.unit_allows_fraction ? '0.001' : '1'}
                        step={item.unit_allows_fraction ? '0.001' : '1'}
                        max={item.track_inventory ? item.stock_level : undefined}
                        value={item.quantity} onChange={event => setQuantity(item.id, event.target.value)}
                        onKeyDown={event => { if (event.key === 'Enter') focusScan(); }}
                        aria-label={`Quantity for ${item.name}${item.unit_abbreviation ? ` in ${item.unit_abbreviation}` : ''}`} />
                      <button onClick={() => { changeQuantity(item, 1); focusScan(); }}
                        aria-label={`Increase quantity of ${item.name}`}><Plus size={16} /></button>
                    </div>
                    <strong>{money(getLineTotal(item))}</strong>
                    <button className="reg-remove" onClick={() => {
                      removeFromCart(item.id);
                      if (item.id === lastScan) setLastScan(null);
                      focusScan();
                    }} aria-label={`Remove ${item.name} from cart`}><Trash2 size={17} /></button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>

        <aside className="reg-bill">
          <div className="reg-total" aria-label="Sale totals">
            <div className="relative">
              <div aria-live="polite" aria-atomic="true">
                <h2>Total due</h2>
                <div className="reg-amount"><span>KES </span><strong>{money(total)}</strong></div>
              </div>
              <div className="reg-count"><ShoppingBag size={16} />
                {items === null ? lineCount + (lineCount === 1 ? ' line' : ' lines') : items + (items === 1 ? ' item' : ' items')}
              </div>
            </div>
            <dl>
              <div><dt>Subtotal</dt><dd>KES {money(subtotal)}</dd></div>
              <div><dt>VAT / tax</dt><dd>KES {money(taxTotal)}</dd></div>
            </dl>
          </div>
          <div className="reg-actions">
            <div className="reg-methods" role="group" aria-label="Payment method">
              <h2>Payment method</h2>
              {isLocalTill() && manualAvailable && (
                <button aria-pressed={choice === 'MANUAL_MPESA'} disabled={!cart.length || blocked || !online} onClick={() => { if (checkoutReady()) enterManual(); }}>
                  <Smartphone size={22} />Manual M-Pesa
                </button>
              )}
              <button aria-pressed={choice === 'CASH'} onClick={() => { setChoice('CASH'); focusScan(); }}>
                <Banknote size={22} />Cash{choice === 'CASH' && <CheckCircle2 size={18} />}
              </button>
              {!isLocalTill() && <button aria-pressed={choice === 'MPESA'} onClick={() => { setChoice('MPESA'); focusScan(); }}>
                <Smartphone size={22} />M-Pesa{choice === 'MPESA' && <CheckCircle2 size={18} />}
              </button>}
            </div>
            <button type="button" className="reg-checkout" disabled={!cart.length || blocked} onClick={beginCheckout}>
              <ShoppingBag size={19} />Checkout <kbd>F8</kbd>
            </button>
            <RegisterActions key={key || 'unassigned'} storageKey={key} target={registerBar} me={me}
              branch={branchId} unit={businessUnitId} shift={shift} cart={cart} money={money}
              locked={locked || Boolean(clientRef.current)} hasBarcode={Boolean(searchTerm.trim())}
              focusScan={focusScan} replaceCart={replaceCart} />
          </div>
        </aside>
      </div>
      <div className="reg-tips">
        <span><kbd>Enter</kbd> Add item or review sale</span>
        <span><kbd>F3</kbd> Cash</span>
        <span><kbd>F4</kbd> M-Pesa</span>
        {!isLocalTill() && manualAvailable && <button onClick={() => { if (checkoutReady()) enterManual(); }} disabled={!cart.length || blocked}>
          Already paid? Manual M-Pesa
        </button>}
      </div>
    </div>
  );
}
