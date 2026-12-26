import React, { useCallback, useEffect, useRef, useState } from 'react';
import QRCode from 'qrcode';
import { CheckCircle2, Copy, RefreshCw, ScanBarcode, Smartphone, Unplug } from 'lucide-react';
import toast from 'react-hot-toast';
import { apiError } from '../services/api';
import {
  createInventoryScannerPairing,
  fetchInventoryPendingScans,
  listScannerSessions,
  revokeScannerPairing,
  revokeScannerSession,
  rowsOf,
} from '../services/scannerApi';
import { INVENTORY_MODES, modeLabel, pairingUrl } from '../lib/intelligentScan';

/**
 * Inventory phone pairing and polling. This deliberately does not persist the
 * pairing token or acknowledge a scan merely because it arrived: the parent
 * workspace acknowledges only after its confirmed business action succeeds.
 */
export default function InventoryScannerPanel({
  activeTab,
  branchId,
  employee,
  mode,
  operation,
  onModeChange,
  onOperationChange,
  onLoadEvent,
  onAcknowledge,
  refreshToken = 0,
}) {
  const [pairing, setPairing] = useState(null);
  const [qrDataUrl, setQrDataUrl] = useState('');
  const [session, setSession] = useState(null);
  const [events, setEvents] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [now, setNow] = useState(() => Date.now());
  const bindingRef = useRef('');
  const sessionRef = useRef(null);
  const pairingRef = useRef(null);
  const binding = `${branchId || ''}|${employee?.id || ''}|${mode}|${operation}`;
  bindingRef.current = binding;
  sessionRef.current = session;
  pairingRef.current = pairing;
  const operationValid = /^[a-z0-9][a-z0-9_.-]{0,63}$/.test(operation);
  const canPair = Boolean(
    branchId && employee?.id && employee.status === 'ACTIVE' &&
    String(employee.branch || '') === String(branchId) && operationValid && mode !== 'CHECKOUT'
  );
  const url = pairingUrl(pairing);

  const refreshSessions = useCallback(async () => {
    if (!canPair) {
      setSession(null);
      return null;
    }
    try {
      const { data } = await listScannerSessions({
        branch: branchId,
        employee: employee.id,
        mode,
        operation,
      });
      if (bindingRef.current !== binding) return undefined;
      const active = rowsOf(data).find((row) => row.status === 'ACTIVE') || null;
      setSession((current) => {
        const unchanged = current?.id === active?.id &&
          current?.status === active?.status &&
          current?.last_seen_at === active?.last_seen_at &&
          current?.device_label === active?.device_label &&
          current?.mode === active?.mode && current?.operation === active?.operation;
        return unchanged ? current : active;
      });
      if (active) {
        setPairing(null);
        setQrDataUrl('');
      }
      return active;
    } catch {
      // A transient poll failure must not destroy a usable pairing or queue.
      return undefined;
    }
  }, [binding, branchId, canPair, employee?.id, mode, operation]);

  const refreshEvents = useCallback(async (activeSession) => {
    if (!activeSession || activeSession.status !== 'ACTIVE' || !canPair) {
      setEvents([]);
      return;
    }
    try {
      const { data } = await fetchInventoryPendingScans({
        branch: branchId,
        employee: employee.id,
        mode,
        operation,
      });
      if (bindingRef.current === binding) setEvents(rowsOf(data));
    } catch {
      // Keep the last visible rows during a brief network interruption. The
      // phone remains authoritative about delivery and the next poll retries.
    }
  }, [binding, branchId, canPair, employee?.id, mode, operation]);

  useEffect(() => () => {
    // A binding is a capability, not just a filter. Do not leave the previous
    // phone active after an explicit binding change or when leaving the page.
    const previous = sessionRef.current;
    const pending = pairingRef.current;
    if (previous?.id) revokeScannerSession(previous.id).catch(() => {});
    if (pending?.id) revokeScannerPairing(pending.id).catch(() => {});
  }, [binding]);

  useEffect(() => {
    setPairing(null);
    setQrDataUrl('');
    setSession(null);
    setEvents([]);
    setError('');
    // An obsolete request must not leave a newly selected binding disabled.
    // Its own completion handler still refuses to apply stale response data.
    setBusy(false);
  }, [binding]);

  useEffect(() => {
    let live = true;
    const tick = async () => {
      const active = await refreshSessions();
      if (live && active) await refreshEvents(active);
      if (live && active === null) setEvents([]);
    };
    tick();
    const timer = setInterval(tick, 2500);
    const clock = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      live = false;
      clearInterval(timer);
      clearInterval(clock);
    };
  }, [refreshSessions, refreshEvents, refreshToken]);

  const createPairing = useCallback(async () => {
    if (!canPair || busy) return;
    setBusy(true);
    setError('');
    try {
      // Replacing a phone revokes its old access before minting a new code.
      if (session) await revokeScannerSession(session.id);
      const { data } = await createInventoryScannerPairing({
        branch: branchId,
        employee: employee.id,
        mode,
        operation: operation.trim(),
      });
      if (bindingRef.current !== binding) return;
      setPairing(data);
      setSession(null);
      setQrDataUrl('');
      try {
        const qr = await QRCode.toDataURL(pairingUrl(data), {
          width: 240,
          margin: 2,
          errorCorrectionLevel: 'M',
        });
        if (bindingRef.current === binding) setQrDataUrl(qr);
      } catch {
        // The copyable link remains usable if QR generation is unavailable.
      }
    } catch (err) {
      if (bindingRef.current === binding) {
        setError(apiError(err, 'Could not pair the inventory phone.'));
      }
    } finally {
      if (bindingRef.current === binding) setBusy(false);
    }
  }, [binding, branchId, busy, canPair, employee?.id, mode, operation, session]);

  const disconnect = async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      if (session) await revokeScannerSession(session.id);
      else if (pairing) await revokeScannerPairing(pairing.id);
      setSession(null);
      setPairing(null);
      setQrDataUrl('');
      setEvents([]);
      toast.success('Inventory phone disconnected.');
    } catch (err) {
      setError(apiError(err, 'Could not disconnect the phone.'));
    } finally {
      setBusy(false);
    }
  };

  const copy = async (text, label) => {
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(text);
      toast.success(`${label} copied.`);
    } catch {
      toast.error(`Select and copy the ${label.toLowerCase()} manually.`);
    }
  };

  const dismiss = async (event) => {
    setBusy(true);
    try {
      await onAcknowledge(event, 'REJECTED', null, 'dismissed');
      await refreshEvents(session);
    } catch (err) {
      setError(apiError(err, 'Could not dismiss that scan.'));
    } finally {
      setBusy(false);
    }
  };

  const expiresIn = pairing?.expires_at
    ? Math.max(0, Math.floor((new Date(pairing.expires_at).getTime() - now) / 1000))
    : null;

  const groups = new Map();
  const groupRepeats = mode === 'STOCK_LOOKUP' || mode === 'PRODUCT_REGISTRATION';
  for (const event of events) {
    const key = groupRepeats ? JSON.stringify([event.barcode, event.barcode_format]) : event.id;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(event);
  }
  const renderScan = (event) => (
    <div className="intel-event" key={event.id}>
      <div><code>{event.barcode}</code><small>{event.barcode_format || 'manual code'} · {new Date(event.created_at).toLocaleTimeString('en-KE')}</small></div>
      <div className="stock-actions">
        <button type="button" className="stock-button" disabled={busy} onClick={() => onLoadEvent(event)}>Load scan</button>
        <button type="button" className="stock-button" disabled={busy} onClick={() => dismiss(event)}>Dismiss</button>
      </div>
    </div>
  );

  return (
    <section className="stock-card intel-scanner-panel" aria-label="Inventory phone scanner">
      <header className="stock-section-head">
        <div><h2><Smartphone size={16} /> Phone scanner</h2>
          <p>Pair to one employee, branch, mode and operation. No till or shift is used. Changing binding or leaving revokes the phone.</p></div>
        <span className="stock-state" data-status={session ? 'POSTED' : 'DRAFT'}>
          {session ? 'CONNECTED' : 'NOT PAIRED'}
        </span>
      </header>
      <div className="stock-form-body">
        <div className="stock-grid">
          {activeTab === 'register' && mode !== 'PRODUCT_REGISTRATION' && (
            <p className="stock-error" role="status">
              Scans open {modeLabel(mode)}. To scan directly into this form, select Product registration and pair again. Changing mode disconnects the current phone.
            </p>
          )}
          <label><span className="stock-label">Scanner mode</span>
            <select className="stock-input" aria-label="Inventory scanner mode" value={mode}
              onChange={(event) => onModeChange(event.target.value)} disabled={busy}>
              {INVENTORY_MODES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select>
          </label>
          <label><span className="stock-label">Operation binding</span>
            <input className="stock-input" aria-label="Scanner operation" value={operation}
              maxLength={64} pattern="[a-z0-9][a-z0-9_.-]{0,63}" disabled={busy}
              onChange={(event) => onOperationChange(event.target.value.toLowerCase())}
              placeholder="e.g. receiving-po-123" />
          </label>
        </div>
        <p className="intel-binding-note">
          {employee?.name || 'No active employee linked'} · {employee?.branch_name || 'Choose a branch'}
          {' '}· {modeLabel(mode)} · <code>{operation || 'operation required'}</code>
        </p>
        {!employee?.id && <p role="alert" className="stock-error">
          Ask an administrator to link this login to an active employee record before pairing.
        </p>}
        {employee?.id && String(employee.branch || '') !== String(branchId) && <p className="intel-binding-note" role="status">
          Pairing is available only at the employee&apos;s assigned branch ({employee.branch_name || 'not set'}). Other workflow tabs may still be used where permissions allow.
        </p>}
        {employee?.status !== 'ACTIVE' && employee?.id && <p role="alert" className="stock-error">The linked employee record is not active.</p>}
        {!operationValid && <p role="alert" className="stock-error">Use 1–64 lowercase letters, digits, dots, dashes or underscores for the operation; start with a letter or digit.</p>}
        {error && <p role="alert" className="stock-error">{error}</p>}

        {session ? (
          <div className="intel-connected" role="status">
            <CheckCircle2 size={18} />
            <div><strong>{session.device_label || 'Connected phone'}</strong>
              <small>{session.branch_name} · {modeLabel(session.mode)} · {session.operation}</small>
              {session.last_seen_at && <small>Last seen {new Date(session.last_seen_at).toLocaleTimeString('en-KE')}</small>}
            </div>
          </div>
        ) : pairing ? (
          <div className="intel-pairing">
            {qrDataUrl ? <img src={qrDataUrl} alt="Inventory phone pairing QR code" className="intel-qr" /> :
              <p role="status">Preparing the pairing QR code…</p>}
            <p className="intel-binding-note">Single-use code; expires in five minutes. The phone gets its own hashed session token.</p>
            <label><span className="stock-label">Pairing link</span>
              <span className="intel-copy-row"><input className="stock-input" readOnly value={url}
                aria-label="Inventory pairing link" onFocus={(event) => event.target.select()} />
                <button type="button" className="stock-button" aria-label="Copy inventory pairing link"
                  onClick={() => copy(url, 'Pairing link')}><Copy size={14} /></button></span>
            </label>
            <label><span className="stock-label">Or pairing code</span>
              <span className="intel-copy-row"><input className="stock-input" readOnly value={pairing.pairing_token}
                aria-label="Inventory pairing code" onFocus={(event) => event.target.select()} />
                <button type="button" className="stock-button" aria-label="Copy inventory pairing code"
                  onClick={() => copy(pairing.pairing_token, 'Pairing code')}><Copy size={14} /></button></span>
            </label>
            <p role="status" className="intel-binding-note">
              {expiresIn === 0 ? 'This code has expired. Generate a new one.' : `Waiting for the phone… ${expiresIn === null ? '' : `${Math.floor(expiresIn / 60)}:${String(expiresIn % 60).padStart(2, '0')} left`}`}
            </p>
          </div>
        ) : null}

        <div className="stock-actions">
          {!session && <button type="button" className="stock-primary" disabled={!canPair || busy}
            onClick={createPairing}><ScanBarcode size={15} /> {pairing ? 'Regenerate code' : 'Pair phone'}</button>}
          {(session || pairing) && <button type="button" className="stock-button" disabled={busy}
            onClick={disconnect}><Unplug size={14} /> Disconnect</button>}
          {session && <button type="button" className="stock-button" disabled={busy}
            onClick={createPairing}><RefreshCw size={14} /> Replace phone</button>}
        </div>

        <div className="intel-event-list">
          <div className="intel-event-head"><strong>Waiting scans</strong><span>{events.length}</span></div>
          <div style={{ maxHeight: '19rem', overflowY: 'auto' }}>
            {Array.from(groups, ([key, scans]) => scans.length === 1 ? renderScan(scans[0]) : (
              <div key={key}>
                {renderScan(scans[0])}
                <details>
                  <summary style={{ cursor: 'pointer', padding: '0.5rem' }}>
                    {scans.length - 1} more scans of {scans[0].barcode}
                  </summary>
                  {scans.slice(1).map(renderScan)}
                </details>
              </div>
            ))}
          </div>
          {!events.length && <p className="intel-empty">No pending scans for this exact binding.</p>}
        </div>
      </div>
    </section>
  );
}
