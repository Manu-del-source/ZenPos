import React, { useCallback, useEffect, useRef, useState } from 'react';
import QRCode from 'qrcode';
import { Camera, CheckCircle2, Copy, RefreshCw, Smartphone, Unplug } from 'lucide-react';
import toast from 'react-hot-toast';
import { apiError } from '../services/api';
import {
  createScannerPairing,
  listScannerSessions,
  revokeScannerSession,
  rowsOf,
} from '../services/scannerApi';
import { RegisterDialog } from './RegisterActions';

/**
 * Pairing dialog for the cashier terminal. The QR code carries only a
 * single-use, five-minute pairing link — never a cashier credential. The
 * phone exchanges it once for its own scanner-session token.
 */
export default function PhoneScannerModal({
  open,
  onClose,
  branchId,
  tillId,
  cashSessionId,
  onSessionChange,
}) {
  const [pairing, setPairing] = useState(null);
  const [qrDataUrl, setQrDataUrl] = useState('');
  const [session, setSession] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const generation = useRef(0);
  const onSessionChangeRef = useRef(onSessionChange);
  onSessionChangeRef.current = onSessionChange;

  const hasBinding = Boolean(branchId && tillId && cashSessionId);

  const pairingUrl = pairing
    ? `${typeof window !== 'undefined' && window.location?.origin ? window.location.origin : ''}${pairing.pairing_path}`
    : '';

  const setActiveSession = useCallback((next) => {
    setSession(next);
    onSessionChangeRef.current?.(next || null);
  }, []);

  const createPairing = useCallback(async () => {
    if (!hasBinding) return;
    const ticket = ++generation.current;
    setBusy(true);
    setError('');
    try {
      const { data } = await createScannerPairing({
        branch: branchId,
        till: tillId,
        cash_session: cashSessionId,
      });
      if (ticket !== generation.current) return;
      setPairing(data);
      setQrDataUrl('');
      try {
        const url = `${typeof window !== 'undefined' && window.location?.origin ? window.location.origin : ''}${data.pairing_path}`;
        const qr = await QRCode.toDataURL(url, { width: 280, margin: 2, errorCorrectionLevel: 'M' });
        if (ticket === generation.current) setQrDataUrl(qr);
      } catch {
        /* The copyable link below still pairs the phone. */
      }
    } catch (err) {
      if (ticket === generation.current) {
        setError(apiError(err, 'Could not start pairing. Check the connection and try again.'));
      }
    } finally {
      if (ticket === generation.current) setBusy(false);
    }
  }, [branchId, cashSessionId, hasBinding, tillId]);

  const refreshSessions = useCallback(async () => {
    if (!hasBinding) return null;
    try {
      const { data } = await listScannerSessions({ till: tillId, cash_session: cashSessionId });
      const rows = rowsOf(data);
      const active = rows.find((row) => row.status === 'ACTIVE') || null;
      setActiveSession(active);
      return active;
    } catch {
      return null;
    }
  }, [cashSessionId, hasBinding, setActiveSession, tillId]);

  // On open: adopt an already-paired phone if there is one, otherwise mint
  // a pairing code. While open, poll so the dialog flips to "connected" as
  // soon as the phone claims the code.
  useEffect(() => {
    if (!open) return undefined;
    setPairing(null);
    setQrDataUrl('');
    setError('');
    let live = true;
    (async () => {
      const active = await refreshSessions();
      if (live && !active && hasBinding) await createPairing();
    })();
    const timer = setInterval(() => { refreshSessions(); }, 3000);
    const clock = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      live = false;
      generation.current += 1;
      clearInterval(timer);
      clearInterval(clock);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, hasBinding]);

  if (!open) return null;

  const expiresInSeconds = pairing?.expires_at
    ? Math.max(0, Math.floor((new Date(pairing.expires_at).getTime() - now) / 1000))
    : null;
  const pairingExpired = expiresInSeconds !== null && expiresInSeconds <= 0 && !session;

  const copyText = async (text, label) => {
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
      else throw new Error('clipboard unavailable');
      toast.success(`${label} copied.`);
    } catch {
      toast.error('Copy failed — select the text and copy it manually.');
    }
  };

  const disconnect = async () => {
    if (!session) return;
    setBusy(true);
    try {
      await revokeScannerSession(session.id);
      setActiveSession(null);
      toast.success('Phone disconnected.');
      await createPairing();
    } catch (err) {
      toast.error(apiError(err, 'Could not disconnect the phone.'));
    } finally {
      setBusy(false);
    }
  };

  const regenerate = async () => {
    setBusy(true);
    try {
      if (session) {
        await revokeScannerSession(session.id);
        setActiveSession(null);
      }
      await createPairing();
    } catch (err) {
      toast.error(apiError(err, 'Could not regenerate the pairing code.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <RegisterDialog title="Phone barcode scanner" close={onClose}>
      {!hasBinding ? (
        <div className="phone-scanner-body">
          <p role="alert">
            Open your shift at a till first, then pair a phone from this register.
            The phone is bound to that shift and stops when the shift closes.
          </p>
          <button type="button" className="btn-secondary w-full" onClick={onClose}>Close</button>
        </div>
      ) : session ? (
        <div className="phone-scanner-body">
          <p className="phone-scanner-connected" role="status">
            <CheckCircle2 size={18} aria-hidden="true" />
            <span>
              <strong>{session.device_label || 'Connected phone'}</strong>
              <small>
                {session.till_name ? `Till ${session.till_name}` : 'This till'}
                {session.last_seen_at ? ` · last seen ${new Date(session.last_seen_at).toLocaleTimeString('en-KE')}` : ''}
              </small>
            </span>
          </p>
          <p className="phone-scanner-note">
            Scans from this phone add products to the current sale, just like the
            USB scanner. They pause automatically while payment is open.
          </p>
          <div className="phone-scanner-actions">
            <button type="button" className="btn-secondary" onClick={disconnect} disabled={busy}>
              <Unplug size={16} /> Disconnect phone
            </button>
            <button type="button" className="btn-secondary" onClick={regenerate} disabled={busy}>
              <RefreshCw size={16} /> Regenerate pairing
            </button>
          </div>
        </div>
      ) : (
        <div className="phone-scanner-body">
          <p className="phone-scanner-note">
            On the phone, scan this code with its camera — or open the link below.
            The code works once and expires in five minutes.
          </p>
          {error && <p role="alert" className="phone-scanner-error">{error}</p>}
          {pairingExpired ? (
            <p role="alert" className="phone-scanner-error">This pairing code has expired.</p>
          ) : qrDataUrl ? (
            <img className="phone-scanner-qr" src={qrDataUrl} alt="Pairing QR code for the phone scanner" />
          ) : pairing ? (
            <p role="status">Preparing the pairing code…</p>
          ) : (
            <p role="status">Starting pairing…</p>
          )}
          {pairing && (
            <>
              <label className="phone-scanner-field">
                <span>Pairing link</span>
                <span className="phone-scanner-copyrow">
                  <input readOnly value={pairingUrl} aria-label="Pairing link" onFocus={(e) => e.target.select()} />
                  <button type="button" className="btn-secondary" aria-label="Copy pairing link"
                    onClick={() => copyText(pairingUrl, 'Pairing link')}>
                    <Copy size={15} />
                  </button>
                </span>
              </label>
              <label className="phone-scanner-field">
                <span>Or paste this code on the phone</span>
                <span className="phone-scanner-copyrow">
                  <input readOnly value={pairing.pairing_token} aria-label="Pairing code"
                    onFocus={(e) => e.target.select()} />
                  <button type="button" className="btn-secondary" aria-label="Copy pairing code"
                    onClick={() => copyText(pairing.pairing_token, 'Pairing code')}>
                    <Copy size={15} />
                  </button>
                </span>
              </label>
              <p className="phone-scanner-note" role="status">
                <Smartphone size={14} aria-hidden="true" />
                {pairingExpired
                  ? ' Generate a new code to continue.'
                  : ` Waiting for the phone… ${expiresInSeconds !== null ? `(${Math.floor(expiresInSeconds / 60)}:${String(expiresInSeconds % 60).padStart(2, '0')} left)` : ''}`}
              </p>
            </>
          )}
          <div className="phone-scanner-actions">
            <button type="button" className="btn-secondary" onClick={regenerate} disabled={busy}>
              <RefreshCw size={16} /> Regenerate code
            </button>
            <button type="button" className="btn-secondary" onClick={() => createPairing()} disabled={busy}>
              <Camera size={16} /> New code
            </button>
          </div>
          {!!error && (
            <button type="button" className="btn-primary w-full" onClick={() => createPairing()} disabled={busy}>
              Try pairing again
            </button>
          )}
        </div>
      )}
    </RegisterDialog>
  );
}
