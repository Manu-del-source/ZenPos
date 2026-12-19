import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle, Barcode, CheckCircle2, ChevronLeft, CloudOff, CreditCard, Minus,
  Package, Plus, Printer, RefreshCw, Smartphone, Trash2, UserRound, Wallet, X,
} from 'lucide-react';
import toast from 'react-hot-toast';
import qz from 'qz-tray';
import api, { apiError } from '../services/api';
import useOfflineSync from '../hooks/useOfflineSync';
import ReceiptPrinter from '../components/ReceiptPrinter';
import SaleReceipt from '../components/SaleReceipt';
import ManualMpesaPayment, { useManualMpesaAccounts } from '../components/ManualMpesaPayment';
import { readDraft, writeDraft } from '../lib/checkoutDraft';
import { usePOSStore } from '../store/posStore';

const money = (value) => Number(value || 0).toLocaleString('en-KE', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const CUSTOMER_PAGE_SIZE = 200;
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
    ['Enter', 'Add barcode; on empty input review checkout'],
    ['F3', 'Take cash payment'],
    ['F4', 'Send an M-Pesa STK push'],
    ['F8', 'Confirm the payment on screen'],
    ['Esc', 'Go back one step'],
  ];
  return (
    <div className="fixed inset-0 z-[80] grid place-items-center bg-slate-950/80 p-4" role="dialog">
      <div className="panel w-full max-w-md">
        <div className="panel-header">
          <h2 className="panel-title">Keyboard shortcuts</h2>
          <button className="btn-secondary !px-3" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>
        <dl className="divide-y divide-slate-200">
          {rows.map(([key, label]) => (
            <div key={key} className="flex items-center justify-between px-5 py-3">
              <dt className="text-sm text-slate-700">{label}</dt>
              <dd><kbd className="kbd">{key}</kbd></dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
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

export default function POS() {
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
  const [customers, setCustomers] = useState([]);
  const [branches, setBranches] = useState([]);
  const [businessUnits, setBusinessUnits] = useState([]);
  const [businessUnitId, setBusinessUnitId] = useState('');
  const [businessUnitsLoading, setBusinessUnitsLoading] = useState(false);
  const [businessUnitsError, setBusinessUnitsError] = useState('');
  const [me, setMe] = useState(null);
  const [branchId, setBranchId] = useState(() => localStorage.getItem('pos.branch') || '');
  const [customerId, setCustomerId] = useState('');
  const [step, setStep] = useState('sale');
  const [method, setMethod] = useState('');
  const [savedSaleTotal, setSavedSaleTotal] = useState(null);
  const [savedSaleBranch, setSavedSaleBranch] = useState(null);
  const { accounts: manualAccounts } = useManualMpesaAccounts(savedSaleBranch || branchId);
  const manualAvailable = manualAccounts.length > 0;
  const [phone, setPhone] = useState('');
  const [cashReceived, setCashReceived] = useState('');
  const [busy, setBusy] = useState(false);
  const [statusMessage, setStatusMessage] = useState('');
  const [outcome, setOutcome] = useState(null);
  const [receiptStage, setReceiptStage] = useState('idle');
  const [receiptError, setReceiptError] = useState('');
  const [printerNames, setPrinterNames] = useState([]);
  const [selectedPrinter, setSelectedPrinter] = useState('');
  const [printerDiscoveryBusy, setPrinterDiscoveryBusy] = useState(false);
  const [showShortcuts, setShowShortcuts] = useState(false);

  const searchRef = useRef(null);
  const scanLock = useRef(false);
  const scanQueue = useRef([]);
  const clientRef = useRef(null);
  const saleRef = useRef(null);
  const pollTimer = useRef(null);
  const mounted = useRef(true);

  const total = savedSaleTotal ?? getTotal();
  const subtotal = getSubtotal();
  const taxTotal = getTaxTotal();
  const lineCount = getCount();
  const cash = Number(cashReceived || 0);
  const change = Math.max(0, cash - total);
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
    setSavedSaleTotal(null);
    setSavedSaleBranch(null);
    setCashReceived('');
    setPhone('');
    setMethod('');
    setCustomerId('');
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
    api.get('/auth/me/')
      .then(({ data }) => {
        setMe(data);
        localStorage.setItem('user', JSON.stringify(data));
        const ids = data?.branch_ids || [];
        if (!branchId && data?.default_branch) setBranchId(data.default_branch);
        else if (!branchId && ids.length === 1) setBranchId(ids[0]);
      })
      .catch(() => setMe(null));

    api.get('/branches/', { params: { page_size: 100 } })
      .then(({ data }) => setBranches(data?.results || []))
      .catch(() => setBranches([]));

    api.get('/customers/', { params: { page_size: CUSTOMER_PAGE_SIZE } })
      .then(({ data }) => setCustomers(data?.results || []))
      .catch(() => setCustomers([]));

    return () => {
      mounted.current = false;
      stopPolling();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (branchId) localStorage.setItem('pos.branch', branchId);
  }, [branchId]);

  // A branch can host several departments (for example, a supermarket and
  // restaurant). Load the branch's active units and make the cashier choose
  // one before starting a sale. A single-unit branch remains automatic.
  useEffect(() => {
    let cancelled = false;
    setBusinessUnitId('');
    setBusinessUnitsError('');
    if (!branchId) {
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
        setBusinessUnitId(activeUnits.length === 1 ? activeUnits[0].id : '');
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
  }, [branchId]);

  // --- payment status polling -------------------------------------------
  const pollPayment = useCallback(async (paymentId, saleId, attempt = 0) => {
    try {
      const { data } = await api.get(`/payments/${paymentId}/`);
      if (!mounted.current) return;

      if (data.status === 'COMPLETED') {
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
          setOutcome({ status: 'awaiting', saleId: draft.saleId, paymentId: payment.id });
          pollPayment(payment.id, draft.saleId);
        } else {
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
    if (!Number.isFinite(requestedQuantity) || requestedQuantity <= 0) {
      toast.error('Enter a valid quantity above zero.');
      return;
    }
    const already = getQuantityFor(product.id);
    if (product.track_inventory) {
      const stock = Number(product.stock_level || 0);
      if (stock <= 0) {
        toast.error(`${product.name} is out of stock.`);
        return;
      }
      if (already + requestedQuantity > stock) {
        toast.error(`Only ${stock} of ${product.name} in stock.`);
        return;
      }
    }
    addToCart(product, requestedQuantity);
  }, [addToCart, getQuantityFor]);

  const changeQuantity = (item, delta) => {
    const change = delta * (item.unit_allows_fraction ? 0.1 : 1);
    if (delta > 0 && item.track_inventory && item.quantity + change > Number(item.stock_level)) {
      toast.error(`Only ${item.stock_level} of ${item.name} in stock.`);
      return;
    }
    updateQuantity(item.id, change);
  };

  const submitSearch = async () => {
    const term = searchTerm.trim();
    if (!term) return;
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
          if (mounted.current) addProduct(data, data.scan_quantity || 1);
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

  // --- checkout ----------------------------------------------------------
  const openReview = () => {
    if (!cart.length || scanLock.current) return;
    if (!branchId || businessUnitsError) {
      toast.error('Select a branch and load its departments before checkout.');
      return;
    }
    if (businessUnitsLoading) {
      toast.error('Loading this branch\'s departments. Please wait.');
      return;
    }
    if (businessUnits.length > 1 && !businessUnitId) {
      toast.error('Select the department for this sale first.');
      return;
    }
    if (!clientRef.current) clientRef.current = newClientReference();
    setStep('review');
  };

  const createSale = async (paymentMethod) => {
    if (!clientRef.current) clientRef.current = newClientReference();
    const payload = {
      client_reference: clientRef.current,
      payment_method: paymentMethod,
      ...(paymentMethod === 'CASH' ? { cash_received: cash.toFixed(2) } : {}),
      customer: customerId || null,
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
        customer: customerId || null,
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
    if (!cart.length || !Number.isFinite(cash) || cash < total || busy) return;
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
    if (!navigator.onLine) {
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
      toast.error(message);
    } finally {
      setPrinterDiscoveryBusy(false);
    }
  };

  const printReceipt = async () => {
    if (!outcome?.saleId || receiptStage === 'processing' || receiptStage === 'printing') return;
    if (!selectedPrinter) {
      toast.error('Connect the local print service and select a printer first.');
      return;
    }
    setReceiptError('');
    setReceiptStage('processing');
    try {
      const { data: receiptHtml } = await api.get(`/sales/${outcome.saleId}/receipt/?paper=80mm`, { responseType: 'text' });
      if (typeof receiptHtml !== 'string' || !receiptHtml.trim()) throw new Error('The receipt service returned an empty receipt.');
      if (!qz.websocket.isActive()) await qz.websocket.connect();
      const config = qz.configs.create(selectedPrinter, { units: 'mm', size: { width: 80, height: 200 }, margins: 0 });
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

  const enterCash = () => {
    if (scanLock.current || busy) return;
    if (saleRef.current || (outcome?.paymentId && outcome?.status !== 'paid')) {
      toast.error('Finish or void the M-Pesa payment for this basket first.');
      return;
    }
    setMethod('CASH');
    setStatusMessage('');
    setOutcome(null);
    setStep('payment');
    setTimeout(() => document.getElementById('cash-received')?.focus(), 50);
  };

  const enterMpesa = () => {
    if (scanLock.current || busy) return;
    if (saleRef.current || (outcome?.paymentId && outcome?.status !== 'paid')) {
      setStep('payment');
      return;
    }
    setMethod('MPESA');
    setStatusMessage('');
    setOutcome(null);
    setStep('payment');
    setTimeout(() => document.getElementById('mpesa-phone')?.focus(), 50);
  };

  const enterManual = () => {
    if (!manualAvailable || busy || scanLock.current || (saleRef.current && method !== 'MANUAL_MPESA')) return;
    setMethod('MANUAL_MPESA');
    setPhone('');
    setStatusMessage('');
    setStep('payment');
  };

  const prepareManualSale = async () => {
    if (busy || saleRef.current || !cart.length || !manualAvailable || !online) return;
    if (localStorage.getItem('pos.till.branch') !== branchId || !localStorage.getItem('pos.till')) {
      toast.error('Open your own till shift before collecting payment.');
      return;
    }
    setBusy(true);
    try {
      const sale = await createSale('MPESA');
      saleRef.current = sale.id;
      setSavedSaleTotal(Number(sale.total_amount));
      setSavedSaleBranch(sale.branch);
      writeDraft({ saleId: sale.id, method: 'MANUAL_MPESA', clientReference: clientRef.current, startedAt: Date.now() });
      setOutcome(null);
    } catch (error) {
      toast.error(apiError(error, 'Sale preparation unavailable. Retry before collecting any payment.'));
    } finally {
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

  // --- keyboard ----------------------------------------------------------
  useEffect(() => {
    const onKeyDown = (event) => {
      if (event.key === 'F1') {
        event.preventDefault();
        setShowShortcuts((open) => !open);
        return;
      }
      if (event.key === 'F2') {
        event.preventDefault();
        if (saleRef.current) { toast.error('Resolve or void the saved M-Pesa sale before scanning again.'); return; }
        setStep('sale');
        searchRef.current?.focus();
        searchRef.current?.select();
        return;
      }
      if (event.key === 'Escape') {
        if (showShortcuts) { setShowShortcuts(false); return; }
        if (isTypingTarget(event.target) && step === 'sale') { setSearchTerm(''); return; }
        if (step === 'review') { setStep('sale'); return; }
        if (step === 'payment') {
          if (saleRef.current) {
            toast.error('The M-Pesa request is still live. Wait for it, or cancel and void the sale.');
            return;
          }
          stopPolling();
          setStep('review');
          return;
        }
        return;
      }
      if (isTypingTarget(event.target) && !event.key.startsWith('F')) return;

      if (step === 'sale' || step === 'review') {
        if (event.key === 'F3') { event.preventDefault(); if (cart.length) enterCash(); }
        if (event.key === 'F4') { event.preventDefault(); if (cart.length) enterMpesa(); }
        if (event.key === 'F8' && step === 'sale' && cart.length) { event.preventDefault(); openReview(); }
      } else if (step === 'payment') {
        if (event.key === 'F8') {
          event.preventDefault();
          if (method === 'CASH') payCash();
          else if (method === 'MPESA' && outcome?.status !== 'awaiting') payMpesa();
        }
        if (event.key === 'F3' && method !== 'CASH') { event.preventDefault(); enterCash(); }
        if (event.key === 'F4' && method !== 'MPESA') { event.preventDefault(); enterMpesa(); }
      } else if (step === 'done') {
        if (event.key === 'F8') { event.preventDefault(); printReceipt(); }
        if (event.key === 'Enter') { event.preventDefault(); resetSale(); }
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, cart.length, method, outcome, showShortcuts, cash, total, busy, phone]);

  useEffect(() => {
    if (step === 'sale') searchRef.current?.focus();
  }, [step]);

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
                The connection dropped before the sale could be recorded. The money is safe: the
                sale is queued on this till and will be recorded automatically — under reference{' '}
                <span className="font-mono">{String(outcome.reference || '').slice(0, 8)}</span> —
                when the connection returns.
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
    return (
      <div className="page-shell !max-w-3xl">
        <Shortcuts open={showShortcuts} onClose={() => setShowShortcuts(false)} />
        {outcome.saleId && <SaleReceipt saleId={outcome.saleId} />}
        <section className="panel mt-6 overflow-hidden">
          <div className="border-b border-emerald-900/40 bg-emerald-500/10 px-6 py-5 text-center">
            <CheckCircle2 className="mx-auto mb-2 text-amber-800" size={34} />
            <h1 className="text-xl font-black text-slate-900">Sale completed</h1>
            <p className="mt-1 text-sm text-amber-800">{outcome.saleNumber}</p>
            {outcome.method === 'MANUAL_MPESA' && <p className="text-sm">Manual M-Pesa · staff-confirmed</p>}
          </div>
          <ReceiptPrinter stage={receiptStage} message={receiptError} total={outcome.total} saleNumber={outcome.saleNumber} method={outcome.method} reference={outcome.reference} />
          <dl className="grid gap-4 p-6 sm:grid-cols-2">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <dt className="text-xs uppercase tracking-wider text-slate-500">Total</dt>
              <dd className="mt-1 text-2xl font-black text-slate-900">KES {money(outcome.total)}</dd>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <dt className="text-xs uppercase tracking-wider text-slate-500">
                {outcome.method === 'CASH' ? 'Change due' : 'M-Pesa reference'}
              </dt>
              <dd className="mt-1 text-2xl font-black text-slate-900">
                {outcome.method === 'CASH'
                  ? `KES ${money(outcome.change ?? 0)}`
                  : (outcome.reference || 'Confirmed')}
              </dd>
            </div>
          </dl>
          <div className="border-t border-slate-200 p-6">
            <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-end">
              <div className="min-w-0 flex-1">
                <label className="mb-2 block text-xs font-semibold text-slate-600" htmlFor="receipt-printer-select">USB receipt printer</label>
                <select id="receipt-printer-select" className="input w-full" value={selectedPrinter} onChange={(event) => setSelectedPrinter(event.target.value)}>
                  <option value="">Select a printer after connecting…</option>
                  {printerNames.map((name) => <option key={name} value={name}>{name}</option>)}
                </select>
                <p className="mt-2 text-xs text-slate-500">Requires QZ Tray running on this till and the USB printer installed in your operating system.</p>
              </div>
              <button className="btn-secondary" onClick={discoverReceiptPrinters} disabled={printerDiscoveryBusy}>
                {printerDiscoveryBusy ? 'Searching…' : 'Find printers'}
              </button>
            </div>
            <div className="flex flex-col gap-3 sm:flex-row">
              <button className="btn-primary flex-1" onClick={printReceipt} disabled={!selectedPrinter || receiptStage === 'processing' || receiptStage === 'printing'}>
                <Printer size={17} /> Print receipt directly <kbd className="kbd kbd--dark">F8</kbd>
              </button>
              <button className="btn-secondary flex-1" onClick={resetSale}>
                New sale <kbd className="kbd kbd--dark">Enter</kbd>
              </button>
            </div>
          </div>
        </section>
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
            <div className="eyebrow">Step 2 of 4 — Review sale</div>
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
              <button className="payment-choice" onClick={enterMpesa}>
                <Smartphone size={22} className="text-amber-800" />
                <span>
                  <b>M-Pesa</b>
                  <small>Send an STK push to the customer's phone.</small>
                </span>
                <kbd className="kbd">F4</kbd>
              </button>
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
        <div className="mb-5 flex items-start justify-between gap-4">
          <div>
            <div className="eyebrow">Step 3 of 4 — Payment</div>
            <h1 className="page-title">{method === 'MANUAL_MPESA' ? 'Manual M-Pesa' : method === 'MPESA' ? 'M-Pesa payment' : 'Cash payment'}</h1>
            <p className="page-subtitle">Amount due KES {money(total)}</p>
          </div>
          {(awaiting || (method === 'MANUAL_MPESA' && saleRef.current)) && (me?.is_superuser || me?.permissions?.includes('sales.refund')) ? (
            <button className="btn-secondary" onClick={voidSale} disabled={busy}>
              <X size={16} /> Cancel &amp; void
            </button>
          ) : (
            <button className="btn-secondary" onClick={() => { if (saleRef.current) { toast.error('Resolve or void this saved sale first.'); return; } stopPolling(); setStep('review'); }} disabled={busy}>
              <ChevronLeft size={16} /> Back
            </button>
          )}
        </div>

        <div className="mb-4 grid grid-cols-2 gap-3">
          <button className={`method-tab ${method === 'CASH' ? 'method-tab--active' : ''}`} onClick={enterCash}>
            <Wallet size={17} /> Cash <kbd className="kbd">F3</kbd>
          </button>
          <button className={`method-tab ${method === 'MPESA' ? 'method-tab--active' : ''}`} onClick={enterMpesa}>
            <Smartphone size={17} /> M-Pesa <kbd className="kbd">F4</kbd>
          </button>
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
            saleRef.current && savedSaleTotal !== null && savedSaleBranch ? (
              awaiting ? <button className="btn-secondary" onClick={retryPayment}>Check existing payment</button> :
                <ManualMpesaPayment key={saleRef.current} branch={savedSaleBranch} saleId={saleRef.current}
                  total={savedSaleTotal} disabled={busy || !online} onBusy={setBusy} onConfirmed={finishManual} />
            ) : saleRef.current ? (
              <button className="btn-secondary" disabled={busy} onClick={() => window.location.reload()}>Reload saved sale before collecting</button>
            ) : (
              <><p className="mb-4 text-sm">Prepare the sale to confirm the total before asking the customer to pay.</p>
              <button className="btn-primary w-full" disabled={busy || !online || !manualAvailable}
                onClick={prepareManualSale}>{busy ? 'Preparing…' : 'Prepare manual payment'}</button></>
            )
          ) : method === 'CASH' ? (
            <>
              <label className="text-xs font-semibold text-slate-600" htmlFor="cash-received">Cash received</label>
              <input
                id="cash-received"
                type="number"
                min="0"
                inputMode="decimal"
                className="input mt-2 h-14 text-xl"
                value={cashReceived}
                disabled={busy}
                onChange={(event) => setCashReceived(event.target.value)}
                onKeyDown={(event) => { if (event.key === 'Enter' && cash >= total) payCash(); }}
                placeholder="0.00"
              />
              <div className="mt-3 flex flex-wrap gap-2">
                {[50, 100, 200, 500, 1000].map((note) => (
                  <button key={note} className="btn-secondary !py-2" onClick={() => setCashReceived(String(note))} disabled={busy}>
                    +{note}
                  </button>
                ))}
                <button className="btn-secondary !py-2" onClick={() => setCashReceived(String(total))} disabled={busy}>
                  Exact
                </button>
              </div>
              <div className="my-6 border-y border-slate-200 py-5 text-center">
                <span className="text-xs uppercase tracking-wider text-slate-500">Change</span>
                <div className={cash >= total ? 'text-4xl font-black text-amber-800' : 'text-4xl font-black text-red-700'}>
                  KES {money(change)}
                </div>
                {cashShort && <p className="mt-2 text-xs text-red-700">Cash received is less than the amount due.</p>}
              </div>
              <button
                className="btn-primary w-full !py-4"
                disabled={busy || cash < total}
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
                onKeyDown={(event) => { if (event.key === 'Enter') payMpesa(); }}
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

  return (
    <div className="page-shell zen-pos-page !max-w-none">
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

      <div className="mb-5 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <div className="eyebrow">Step 1 of 4 — Current sale</div>
          <h1 className="page-title">Point of sale</h1>
          <p className="page-subtitle">Scan a barcode, review the sale, then take payment.</p>
        </div>
        <div className="flex items-center gap-3 text-xs text-slate-500">
          <button className="btn-secondary !py-2" onClick={() => setShowShortcuts(true)}>
            Shortcuts <kbd className="kbd kbd--dark">F1</kbd>
          </button>
          {branchOptions.length > 1 && (
            <label className="flex items-center gap-2">
              <span className="uppercase tracking-wider">Branch</span>
              <select className="input !w-auto !py-2" value={branchId} disabled={cart.length > 0 || scanning} onChange={(event) => setBranchId(event.target.value)}>
                <option value="">Select…</option>
                {branchOptions.map((branch) => (
                  <option key={branch.id} value={branch.id}>{branch.name}</option>
                ))}
              </select>
            </label>
          )}

        </div>
      </div>

      <div className="grid gap-4">
        <section className="rounded-xl border border-slate-200 bg-white p-4">
          <label htmlFor="pos-business-unit" className="block text-sm font-semibold text-slate-900">Department</label>
          <select id="pos-business-unit" className="input mt-2 w-full" value={businessUnitId}
            disabled={!branchId || scanning || businessUnitsLoading || Boolean(saleRef.current)}
            onChange={(event) => setBusinessUnitId(event.target.value)}>
            <option value="">{businessUnitsLoading ? "Loading departments…" : "Select department…"}</option>
            {businessUnits.map((unit) => <option key={unit.id} value={unit.id}>{unit.name}</option>)}
          </select>
          {!branchId && <p className="mt-2 text-sm text-amber-800">Select a branch first.</p>}
          {businessUnitsError && <p className="mt-2 text-sm text-red-700" role="alert">{businessUnitsError}</p>}
          {branchId && !businessUnitsLoading && !businessUnitsError && !businessUnits.length && <p className="mt-2 text-sm text-slate-600">No active departments returned for this branch.</p>}
        </section>
        <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm shadow-slate-900/5">
          <div className="border-b border-slate-200 bg-white px-4 py-5 sm:px-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="mb-1 text-xs font-bold uppercase tracking-[0.18em] text-amber-800">Cashier terminal</div>
                <h2 className="text-lg font-bold text-slate-900">Scan a product barcode</h2>
                <p className="mt-1 text-sm text-slate-600">Use a USB scanner or enter a barcode, then press Enter.</p>
              </div>
              <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                <Package size={16} className="text-amber-800" />
                <span>{lineCount} line{lineCount === 1 ? '' : 's'} in cart</span>
                <span className="mx-1 h-4 w-px bg-slate-200" />
                <span className="font-bold text-slate-900">KES {money(total)}</span>
              </div>
            </div>
            <div className="relative mt-5">
              <Barcode size={20} className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-amber-800" />
              <input
                ref={searchRef}
                className="h-16 w-full rounded-xl border border-slate-300 bg-white py-4 pl-12 pr-28 text-base text-slate-900 shadow-inner outline-none placeholder:text-slate-500 focus:border-amber-400 focus:ring-2 focus:ring-amber-400/20"
                placeholder="Scan or enter barcode…"
                value={searchTerm}
                onChange={(event) => setSearchTerm(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault();
                    if (searchTerm.trim()) submitSearch();
                    else if (cart.length) openReview();
                  }
                }}
                aria-label="Scan product barcode"
                autoComplete="off"
              />
              <button
                type="button"
                onClick={submitSearch}
                aria-label="Add scanned barcode"
                title="Add product to cart"
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded-lg bg-orange-600 px-4 py-2.5 text-sm font-bold text-white transition hover:bg-orange-700 disabled:cursor-not-allowed disabled:opacity-50"
                disabled={!searchTerm.trim()}
              >
                Add item
              </button>
              {scanError && <p className="mt-3 text-sm text-red-700" role="alert">{scanError}</p>}
              {scanning && <p className="mt-3 text-sm text-amber-900" role="status">Looking up barcode…</p>}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
              <span><kbd className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-slate-700">Enter</kbd> Add product; press Enter again to checkout</span>
              <span><kbd className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-slate-700">F2</kbd> Scan</span>
              <span><kbd className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-slate-700">F8</kbd> Checkout</span>
            </div>
          </div>

          <div className="grid gap-4 p-4 sm:grid-cols-3 sm:p-6">
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-500"><Package size={15} /> Cart lines</div>
              <div className="mt-2 text-2xl font-black text-slate-900">{lineCount}</div>
              <p className="mt-1 text-xs text-slate-500">Separate product lines</p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-500"><Wallet size={15} /> Subtotal</div>
              <div className="mt-2 text-2xl font-black text-slate-900">KES {money(subtotal)}</div>
              <p className="mt-1 text-xs text-slate-500">Before VAT / tax</p>
            </div>
            <div className="rounded-xl border border-amber-400/40 bg-amber-400/10 p-4">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-amber-900"><CreditCard size={15} /> Total due</div>
              <div className="mt-2 text-2xl font-black text-amber-900">KES {money(total)}</div>
              <p className="mt-1 text-xs text-slate-600">{taxTotal > 0 ? `Includes KES ${money(taxTotal)} VAT / tax` : 'VAT / tax calculated at checkout'}</p>
            </div>
          </div>
          <div className="flex flex-col gap-3 border-t border-slate-200 bg-slate-50 p-4 sm:flex-row sm:items-center sm:justify-between sm:px-6">
            <p className="text-sm text-slate-600">{cart.length ? 'Keep scanning to add items. Press Enter with the search box empty to review the sale and choose Cash or M-Pesa.' : 'Ready for the next barcode scan.'}</p>
            <div className="flex gap-2">
              <button className="rounded-lg bg-orange-600 px-4 py-2.5 text-sm font-bold text-white transition hover:bg-orange-700 disabled:cursor-not-allowed disabled:opacity-40" disabled={!cart.length || businessUnitsLoading || Boolean(businessUnitsError) || (businessUnits.length > 1 && !businessUnitId)} onClick={openReview}>Checkout <kbd className="ml-1 rounded border border-white/40 px-1.5 py-0.5">F8</kbd></button>
            </div>
          </div>
        </section>

        <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm shadow-slate-900/5" aria-labelledby="pos-cart-title">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-4 sm:px-6">
            <div>
              <h2 id="pos-cart-title" className="text-base font-bold text-slate-900">Current cart</h2>
              <p className="mt-1 text-sm text-slate-700">{lineCount} product line{lineCount === 1 ? '' : 's'} · quantities and totals update as you scan</p>
            </div>
            {cart.length > 0 && (
              <button className="btn-secondary !py-2 !text-red-700 hover:!text-red-800" disabled={scanning} onClick={clearCart}>Clear cart</button>
            )}
          </div>
          {cart.length === 0 ? (
            <div className="px-5 py-10 text-center">
              <Package className="mx-auto mb-3 text-slate-500" size={28} />
              <p className="font-semibold text-slate-700">Your cart is empty</p>
              <p className="mt-1 text-sm text-slate-600">Scan or enter a barcode. Added products will stay visible here.</p>
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[600px] text-sm" aria-label="Transaction items">
                  <thead className="bg-white text-left text-xs uppercase text-slate-600">
                    <tr><th className="p-4">Description</th><th className="p-4">Quantity</th><th className="p-4 text-right">Unit price</th><th className="p-4 text-right">Line total</th><th className="p-4"><span className="sr-only">Remove</span></th></tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {cart.map((item) => (
                      <tr key={item.id} className="bg-white">
                        <td className="p-4 font-semibold text-slate-900">{item.name}</td>
                        <td className="p-4">
                          <div className="inline-flex items-center rounded-lg border border-slate-300 bg-white">
                            <button className="p-2 text-slate-700 hover:text-slate-900" onClick={() => changeQuantity(item, -1)} aria-label={`Decrease quantity of ${item.name}`}><Minus size={14} /></button>
                            <input type="number" min={item.unit_allows_fraction ? '0.001' : '1'} step={item.unit_allows_fraction ? '0.001' : '1'} max={item.track_inventory ? item.stock_level : undefined} className="w-20 border-0 bg-transparent text-center text-sm font-bold text-slate-900 outline-none" value={item.quantity} onChange={(event) => setQuantity(item.id, event.target.value)} aria-label={`Quantity for ${item.name}${item.unit_abbreviation ? ` in ${item.unit_abbreviation}` : ''}`} />
                            <button className="p-2 text-slate-700 hover:text-slate-900" onClick={() => changeQuantity(item, 1)} aria-label={`Increase quantity of ${item.name}`}><Plus size={14} /></button>
                          </div>
                        </td>
                        <td className="p-4 text-right tabular-nums text-slate-700">KES {money(item.price)}{item.unit_abbreviation ? ` / ${item.unit_abbreviation}` : ''}</td>
                        <td className="p-4 text-right font-bold tabular-nums text-slate-900">KES {money(getLineTotal(item))}</td>
                        <td className="p-4 text-right"><button className="text-slate-700 hover:text-red-700" onClick={() => removeFromCart(item.id)} aria-label={`Remove ${item.name} from cart`}><Trash2 size={17} /></button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="border-t border-slate-200 bg-white p-4 sm:p-6">
                <div className="ml-auto max-w-md space-y-3">
                  <div className="flex justify-between gap-4 text-sm text-slate-900"><span className="font-semibold">Subtotal</span><span className="font-bold tabular-nums">KES {money(subtotal)}</span></div>
                  <div className="flex justify-between gap-4 text-sm text-slate-900"><span className="font-semibold">VAT / tax</span><span className="font-bold tabular-nums">KES {money(taxTotal)}</span></div>
                  <div className="flex items-center justify-between gap-4 rounded-xl border border-amber-400/40 bg-amber-400/10 p-4">
                    <span className="text-sm font-bold uppercase tracking-wide text-amber-900">Total due</span>
                    <span className="text-2xl font-black tabular-nums text-amber-900">KES {money(total)}</span>
                  </div>
                  <button className="w-full rounded-lg bg-orange-600 px-4 py-3 text-sm font-bold text-white transition hover:bg-orange-700 disabled:cursor-not-allowed disabled:opacity-40" disabled={!cart.length || businessUnitsLoading || Boolean(businessUnitsError) || (businessUnits.length > 1 && !businessUnitId)} onClick={openReview}>
                    Checkout and payment <kbd className="ml-1 rounded border border-white/40 px-1.5 py-0.5">F8</kbd>
                  </button>
                  <p className="text-right text-xs text-slate-600">Press Enter with the search field empty to continue to checkout.</p>
                </div>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}

