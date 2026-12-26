import React, { useEffect, useRef, useState } from 'react';
import api, { apiError } from '../services/api';
import { canTryApi } from '../services/localTill';

const cents = (value) => Math.round(Number(value) * 100);
const formatAmount = (value) => Number.isFinite(Number(value)) ? (cents(value) / 100).toFixed(2) : '';
const validAmount = (value) => /^\d+(\.\d{1,2})?$/.test(value) && Number.isSafeInteger(cents(value));
const validReference = (value) => !value || (/^[A-Z0-9]{8,20}$/.test(value) && /[A-Z]/.test(value) && /\d/.test(value));

export default function ManualMpesaPayment({ branch, saleId, total, disabled, split = false, formId, submitRef, onConfirmed, onBusy }) {
  const [receipt, setReceipt] = useState('');
  const [amount, setAmount] = useState(() => formatAmount(total));
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const inFlight = useRef(false);
  const activeSale = useRef(saleId);
  const outstanding = cents(total);
  const entered = cents(amount);
  const reference = receipt.trim().toUpperCase();
  const amountValid = validAmount(amount) && entered > 0 && (split ? entered <= outstanding : entered === outstanding);
  const valid = outstanding > 0 && amountValid && validReference(reference);

  useEffect(() => {
    if (activeSale.current !== saleId) {
      activeSale.current = saleId;
      setAmount(formatAmount(total));
      setReceipt('');
      setError('');
      setDone(false);
    } else if (!done) {
      setAmount(formatAmount(total));
    }
  }, [saleId, total, done]);

  async function submit(event) {
    event?.preventDefault();
    if (!saleId || disabled || inFlight.current || done) return;
    if (!valid) {
      if (!validReference(reference)) setError('Enter an M-Pesa transaction reference of 8–20 letters and numbers, or leave it blank.');
      else if (!validAmount(amount) || entered <= 0) setError('Enter a positive amount received.');
      else if (entered > outstanding) setError(`That amount exceeds the outstanding balance of KES ${formatAmount(total)}.`);
      else setError(`Insufficient payment. The outstanding balance is KES ${formatAmount(total)}.`);
      return;
    }
    if (!canTryApi()) {
      setError('A live connection is required. Do not collect payment again.');
      return;
    }
    inFlight.current = true;
    setBusy(true);
    onBusy?.(true);
    setError('');
    try {
      const { data } = await api.post('/payments/manual-confirm/', {
        sale: saleId, amount: formatAmount(amount), ...(reference ? { receipt: reference } : {}),
      });
      if (!data?.manual_confirmation || data.status !== 'COMPLETED' || String(data.sale) !== String(saleId) ||
          (data.method && data.method !== 'MPESA') || (data.source && data.source !== 'MANUAL') ||
          (reference && (data.provider_reference || '').toUpperCase() !== reference) ||
          cents(data.amount) !== entered) {
        throw new Error('Unconfirmed response');
      }
      setDone(true);
      onConfirmed?.(data);
    } catch (err) {
      setError(apiError(err, 'Confirmation unavailable. Do not collect again; retry this sale.'));
    } finally {
      inFlight.current = false;
      setBusy(false);
      onBusy?.(false);
    }
  }

  if (submitRef) submitRef.current = submit;
  if (!branch || !saleId) return null;
  if (done) return <p className="text-sm font-semibold text-emerald-700" role="status">Manual M-Pesa payment recorded.</p>;
  return (
    <form id={formId} className="space-y-3 rounded-xl border border-slate-300 p-4" onSubmit={submit}
      onKeyDown={(event) => {
        if (event.key === 'Enter' && event.target?.tagName === 'INPUT') {
          event.preventDefault();
          if (!event.repeat) submit(event);
        }
      }}>
      <h3 className="font-bold">Manual M-Pesa · KES {formatAmount(total)}</h3>
      <p className="text-sm text-slate-600">Record money already received. {split ? 'Enter only the M-Pesa portion; any balance can be settled in cash.' : 'Do not request another payment.'}</p>
      <label className="block text-sm font-semibold">Amount received (KES)
        <input aria-label="Amount received (KES)" className="input mt-1 w-full" type="number" inputMode="decimal"
          min="0.01" max={formatAmount(total)} step="0.01" required value={amount} disabled={busy || disabled}
          onChange={(event) => { setAmount(event.target.value); setError(''); }} />
      </label>
      <label className="block text-sm font-semibold">M-Pesa transaction reference (optional)
        <input aria-label="M-Pesa transaction reference" className="input mt-1 w-full" autoComplete="off" maxLength={20}
          placeholder="e.g. TEST1234AB" value={receipt} disabled={busy || disabled}
          onChange={(event) => { setReceipt(event.target.value.toUpperCase()); setError(''); }} />
      </label>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <button type="submit" className="btn-primary w-full !py-4 !text-base font-bold" disabled={!valid || busy || Boolean(disabled)}>
        {busy ? 'Recording…' : 'Complete Payment'}
      </button>
      <p className="text-xs text-slate-500">Staff-confirmed, not verified through the Safaricom API. Press Enter to complete.</p>
    </form>
  );
}
