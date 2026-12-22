import { canTryApi } from '../services/localTill';
import React, { useEffect, useRef, useState } from 'react';
import api, { apiError } from '../services/api';

export function useManualMpesaAccounts(branch) {
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState({ accounts: [], error: '', branch: null });
  useEffect(() => {
    let cancelled = false;
    if (branch) {
      api.get('/payments/manual-accounts/', { params: { branch } })
        .then(({ data }) => {
          if (!cancelled) setState({ accounts: Array.isArray(data?.results) ? data.results : [], error: '', branch });
        })
        .catch(() => {
          if (!cancelled) setState({ accounts: [], error: 'Could not load merchant accounts. Refresh before collecting manually.', branch });
        });
    }
    return () => { cancelled = true; };
  }, [branch, revision]);
  const current = state.branch === branch ? state : { accounts: [], error: '' };
  return { ...current, retry: () => setRevision((value) => value + 1) };
}

export default function ManualMpesaPayment({ branch, saleId, total, disabled, onConfirmed, onBusy }) {
  const { accounts, error: accountsError, retry } = useManualMpesaAccounts(branch);
  const [account, setAccount] = useState('');
  const [receipt, setReceipt] = useState('');
  const [amount, setAmount] = useState('');
  const [checked, setChecked] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const inFlight = useRef(false);
  const selected = accounts.find((row) => String(row.id) === account)
    || (accounts.length === 1 ? accounts[0] : null);
  const valid = selected && /^[A-Z0-9]{8,20}$/.test(receipt.trim().toUpperCase())
    && /[A-Z]/i.test(receipt) && /\d/.test(receipt)
    && /^\d+(\.\d{1,2})?$/.test(amount)
    && Math.round(Number(amount) * 100) === Math.round(Number(total) * 100) && Number(total) > 0 && checked;

  async function submit(event) {
    event.preventDefault();
    if (!valid || !saleId || disabled || inFlight.current || done) return;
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
        sale: saleId, account: selected.id, receipt: receipt.trim().toUpperCase(),
        amount, confirmed: true,
      });
      if (!data?.manual_confirmation || data.status !== 'COMPLETED' || data.sale !== saleId ||
          data.provider_reference !== receipt.trim().toUpperCase() ||
          String(data.manual_shortcode) !== String(selected.shortcode) ||
          Math.round(Number(data.amount) * 100) !== Math.round(Number(total) * 100)) {
        throw new Error('Unconfirmed response');
      }
      setDone(true);
      setReceipt('');
      setAmount('');
      setChecked(false);
      onConfirmed?.(data);
    } catch (err) {
      setError(apiError(err, 'Confirmation unavailable. Do not collect again; retry with the same receipt.'));
    } finally {
      inFlight.current = false;
      setBusy(false);
      onBusy?.(false);
    }
  }

  if (!branch || !saleId) return null;
  if (accountsError) return <p role="alert" className="text-sm text-amber-800">{accountsError} <button type="button" onClick={retry} className="underline">Retry</button></p>;
  if (!accounts.length) return null;
  if (done) return <p className="text-sm text-emerald-600">Staff-confirmed payment recorded. Await manager statement review.</p>;
  return (
    <form className="space-y-3 rounded-xl border border-slate-600 p-4" onSubmit={submit}>
      <h3 className="font-bold">Manual M-Pesa · KES {Number(total).toFixed(2)}</h3>
      <p className="text-sm">If the customer already paid, do not request another payment. Verify the receipt code, amount and shortcode on the merchant device. A customer screenshot is insufficient.</p>
      <label className="block text-sm font-semibold">Merchant shortcode
        <select className="input mt-1 w-full" value={selected ? String(selected.id) : ''} disabled={busy || disabled}
          onChange={(event) => { setAccount(event.target.value); setChecked(false); }}>
          <option value="">Choose merchant account</option>
          {accounts.map((row) => <option key={row.id} value={row.id}>{row.shortcode}</option>)}
        </select>
      </label>
      <label className="block text-sm font-semibold">M-Pesa transaction code
        <input aria-label="M-Pesa transaction code" className="input mt-1 w-full" autoComplete="off" maxLength={20}
          placeholder="e.g. TEST1234AB" required value={receipt} disabled={busy || disabled} onChange={(event) => { setReceipt(event.target.value.toUpperCase()); setChecked(false); }} />
      </label>
      <label className="block text-sm font-semibold">Amount received (KES)
        <input aria-label="Merchant amount received" className="input mt-1 w-full" type="number" inputMode="decimal"
          min="0.01" step="0.01" required value={amount} disabled={busy || disabled}
          onChange={(event) => { setAmount(event.target.value); setChecked(false); }} />
      </label>
      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" checked={checked} disabled={busy || disabled} onChange={(event) => setChecked(event.target.checked)} />
        I checked the merchant-side receipt, amount and shortcode. I confirm the business received this payment.
      </label>
      {error && <p role="alert" className="text-sm text-red-500">{error} Do not request another payment until resolved.</p>}
      <button type="submit" className="btn-primary w-full" disabled={!valid || busy || disabled}>
        {busy ? 'Recording…' : 'Record staff-confirmed payment'}
      </button>
      <p className="text-xs text-slate-500">Not verified through the Safaricom API. A separate manager reviews it against the merchant statement.</p>
    </form>
  );
}
