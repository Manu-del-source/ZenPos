import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { BrowserMultiFormatReader } from '@zxing/browser';
import { BarcodeFormat, DecodeHintType } from '@zxing/library';
import {
  AlertTriangle, Camera, CheckCircle2, Flashlight, FlashlightOff, Keyboard,
  RefreshCw, ScanBarcode, Smartphone, Unplug, Video, VideoOff,
} from 'lucide-react';
import {
  claimScannerPairing,
  clearScannerToken,
  disconnectScannerSession,
  getScannerSession,
  heartbeatScannerSession,
  pollScanAck,
  readScannerToken,
  saveScannerToken,
  ScannerApiError,
  submitScanEvent,
} from '../services/scannerApi';
import {
  cameraSecureContext,
  createScanGuard,
  describeCameraError,
  newClientEventId,
  parsePairingInput,
  validateBarcode,
} from '../lib/mobileScanner';
import './MobileScanner.css';

const SCAN_FORMATS = [
  BarcodeFormat.EAN_13, BarcodeFormat.EAN_8, BarcodeFormat.UPC_A, BarcodeFormat.UPC_E,
  BarcodeFormat.CODE_128, BarcodeFormat.CODE_39, BarcodeFormat.ITF,
];

const formatName = (value) => {
  const key = Object.keys(BarcodeFormat).find((name) => BarcodeFormat[name] === value);
  return key || '';
};

const INVENTORY_OUTCOME_MESSAGES = {
  REGISTERED: 'registered',
  RECEIVED: 'received and posted to stock',
  COUNTED: 'counted',
  LOOKED_UP: 'looked up',
  PROCESSED: 'processed',
};

const REJECTED_MESSAGES = {
  checkout_locked: 'The till is taking payment, so this scan was not added. Scan it again when the sale screen is back.',
  out_of_stock: 'That product is out of stock at the till.',
  invalid_quantity: 'The till could not add that quantity.',
  lookup_failed: 'The till could not look that barcode up. Scan it again at the register.',
};

function deviceLabel() {
  if (typeof navigator === 'undefined') return 'Mobile scanner';
  const ua = navigator.userAgent || '';
  if (/Android/i.test(ua)) return 'Android phone';
  if (/iPhone|iPad|iPod/i.test(ua)) return 'iPhone';
  return 'Mobile scanner';
}

const isAuthFailure = (error) => error instanceof ScannerApiError && [401, 403].includes(error.status);

export default function MobileScanner() {
  const location = useLocation();
  const [phase, setPhase] = useState('connecting'); // connecting | ready | pairing | revoked
  const [pairingInput, setPairingInput] = useState('');
  const [pairingError, setPairingError] = useState('');
  const [session, setSession] = useState(null);
  const [connection, setConnection] = useState('connected');
  const [cameraRunning, setCameraRunning] = useState(false);
  const [cameraError, setCameraError] = useState('');
  const [starting, setStarting] = useState(false);
  const [torchOn, setTorchOn] = useState(false);
  const [torchSupported, setTorchSupported] = useState(false);
  const [devices, setDevices] = useState([]);
  const [sending, setSending] = useState(false);
  const [lastBarcode, setLastBarcode] = useState('');
  const [lastAdded, setLastAdded] = useState(null);
  const [lastResult, setLastResult] = useState(null); // {kind, message}
  const [manualVisible, setManualVisible] = useState(false);
  const [manualBarcode, setManualBarcode] = useState('');

  const videoRef = useRef(null);
  const readerRef = useRef(null);
  const controlsRef = useRef(null);
  const guardRef = useRef(null);
  if (!guardRef.current) guardRef.current = createScanGuard();
  const tokenRef = useRef(null);
  const queueRef = useRef(Promise.resolve());
  const wakeLockRef = useRef(null);
  const audioRef = useRef(null);
  const mountedRef = useRef(true);
  const deviceIndexRef = useRef(0);
  const cameraRunningRef = useRef(false);

  const secure = cameraSecureContext(typeof window !== 'undefined' ? window : undefined);

  /* ---------------- feedback helpers ---------------- */

  const ensureAudio = useCallback(() => {
    try {
      const Ctor = typeof window !== 'undefined' && (window.AudioContext || window.webkitAudioContext);
      if (!Ctor) return null;
      if (!audioRef.current) audioRef.current = new Ctor();
      if (audioRef.current.state === 'suspended') audioRef.current.resume();
      return audioRef.current;
    } catch {
      return null;
    }
  }, []);

  const beep = useCallback((frequencies) => {
    const ctx = ensureAudio();
    if (!ctx) return;
    try {
      frequencies.forEach(([frequency, offsetMs, durationMs]) => {
        const oscillator = ctx.createOscillator();
        const gain = ctx.createGain();
        oscillator.type = 'sine';
        oscillator.frequency.value = frequency;
        gain.gain.setValueAtTime(0.12, ctx.currentTime + offsetMs / 1000);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + (offsetMs + durationMs) / 1000);
        oscillator.connect(gain).connect(ctx.destination);
        oscillator.start(ctx.currentTime + offsetMs / 1000);
        oscillator.stop(ctx.currentTime + (offsetMs + durationMs) / 1000);
      });
    } catch { /* sound is feedback, never a blocker */ }
  }, [ensureAudio]);

  const vibrate = useCallback((pattern) => {
    try {
      if (typeof navigator !== 'undefined' && navigator.vibrate) navigator.vibrate(pattern);
    } catch { /* ignore */ }
  }, []);

  const acquireWakeLock = useCallback(async () => {
    try {
      if (typeof navigator !== 'undefined' && navigator.wakeLock) {
        wakeLockRef.current = await navigator.wakeLock.request('screen');
      }
    } catch { /* unsupported or denied: scanning still works */ }
  }, []);

  const releaseWakeLock = useCallback(() => {
    try {
      wakeLockRef.current?.release();
    } catch { /* ignore */ }
    wakeLockRef.current = null;
  }, []);

  /* ---------------- session lifecycle ---------------- */

  const stripPairingFromUrl = useCallback(() => {
    try {
      if (typeof window !== 'undefined' && window.history?.replaceState) {
        window.history.replaceState({}, '', '/scanner');
      }
    } catch { /* ignore */ }
  }, []);

  const handleRevoked = useCallback(() => {
    tokenRef.current = null;
    clearScannerToken();
    setSession(null);
    setConnection('revoked');
    setPhase('revoked');
    setLastResult({
      kind: 'error',
      message: 'This phone is no longer paired. Ask the cashier to pair it again from the till.',
    });
    // Camera stops with the session.
    controlsRef.current?.stop();
    controlsRef.current = null;
    cameraRunningRef.current = false;
    setCameraRunning(false);
    releaseWakeLock();
  }, [releaseWakeLock]);

  const adoptSession = useCallback((token, info) => {
    tokenRef.current = token;
    saveScannerToken(token);
    setSession(info);
    setConnection('connected');
    setPhase('ready');
    setPairingError('');
  }, []);

  const claimPairing = useCallback(async (rawInput) => {
    const token = parsePairingInput(rawInput);
    if (!token) {
      setPairingError('Paste the pairing link or code from the till, then tap Connect phone.');
      return;
    }
    setPhase('connecting');
    setPairingError('');
    try {
      const data = await claimScannerPairing(token, deviceLabel());
      if (!mountedRef.current) return;
      adoptSession(data.scanner_token, data);
    } catch (error) {
      if (!mountedRef.current) return;
      setPhase('pairing');
      setPairingError(
        isAuthFailure(error) || error.status === 400
          ? 'That pairing code is invalid or has expired. Generate a new code at the till and try again.'
          : error.message || 'Could not pair this phone. Try again.',
      );
    } finally {
      stripPairingFromUrl();
    }
  }, [adoptSession, stripPairingFromUrl]);

  // Entry: pairing link in the URL wins; otherwise resume a stored token.
  useEffect(() => {
    mountedRef.current = true;
    const fromUrl = parsePairingInput(location.search || '');
    if (fromUrl) {
      claimPairing(fromUrl);
    } else {
      const stored = readScannerToken();
      if (stored) {
        tokenRef.current = stored;
        getScannerSession(stored)
          .then((info) => {
            if (mountedRef.current) adoptSession(stored, info);
          })
          .catch((error) => {
            if (!mountedRef.current) return;
            if (isAuthFailure(error)) handleRevoked();
            else {
              // Offline at load: keep the token and let the heartbeat
              // reconnect rather than forcing a fresh pairing.
              setSession(null);
              setPhase('ready');
              setConnection('reconnecting');
            }
          });
      } else {
        setPhase('pairing');
      }
    }
    return () => {
      mountedRef.current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Heartbeat + reconnection. Nothing is queued locally for replay: while
  // disconnected a scan attempt fails loudly and must be taken again.
  useEffect(() => {
    if (phase !== 'ready') return undefined;
    let live = true;
    const beat = async () => {
      const token = tokenRef.current;
      if (!token) return;
      try {
        const info = await heartbeatScannerSession(token);
        if (!live) return;
        setSession(info);
        setConnection('connected');
      } catch (error) {
        if (!live) return;
        if (isAuthFailure(error)) handleRevoked();
        else setConnection('reconnecting');
      }
    };
    const timer = setInterval(beat, 15000);
    const onVisible = () => {
      if (document.visibilityState === 'visible') {
        beat();
        if (cameraRunningRef.current) acquireWakeLock();
      }
    };
    document.addEventListener?.('visibilitychange', onVisible);
    return () => {
      live = false;
      clearInterval(timer);
      document.removeEventListener?.('visibilitychange', onVisible);
    };
  }, [phase, handleRevoked, acquireWakeLock]);

  const disconnect = async () => {
    const token = tokenRef.current;
    stopCamera();
    if (token) {
      try {
        await disconnectScannerSession(token);
      } catch { /* already gone is still disconnected */ }
    }
    tokenRef.current = null;
    clearScannerToken();
    setSession(null);
    setPhase('pairing');
    setLastResult(null);
    setLastAdded(null);
    setLastBarcode('');
  };

  /* ---------------- scanning ---------------- */

  const processScan = useCallback(async (barcode, barcodeFormat) => {
    const token = tokenRef.current;
    if (!token) return;
    setLastBarcode(barcode);
    setSending(true);
    const inventory = session?.mode && session.mode !== 'CHECKOUT';
    setLastResult({
      kind: 'sending',
      message: `Sending ${barcode} to ${inventory ? 'the inventory workspace' : 'the till'}…`,
    });
    const startedAt = Date.now();
    void startedAt;
    try {
      const submitted = await submitScanEvent(token, {
        clientEventId: newClientEventId(),
        barcode,
        barcodeFormat,
      });
      const settled = await pollScanAck(token, submitted.id, { timeoutMs: 15000 });
      if (settled?.status === 'ACKED' &&
          (settled.outcome === 'ADDED' || INVENTORY_OUTCOME_MESSAGES[settled.outcome])) {
        setLastAdded({ name: settled.product_name || 'Product', barcode });
        setLastResult({
          kind: 'success',
          message: settled.outcome === 'ADDED'
            ? `${settled.product_name || 'Product'} added to the sale.`
            : `${settled.product_name || 'Product'} ${INVENTORY_OUTCOME_MESSAGES[settled.outcome]}.`,
        });
        beep([[880, 0, 90], [1318, 110, 120]]);
        vibrate(70);
      } else if (settled?.status === 'ACKED' && settled.outcome === 'NOT_FOUND') {
        setLastResult({ kind: 'error', message: `Product not found: ${barcode}` });
        beep([[220, 0, 140], [220, 180, 140]]);
        vibrate([60, 40, 60]);
      } else if (settled?.status === 'ACKED') {
        setLastResult({
          kind: 'error',
          message: REJECTED_MESSAGES[settled.outcome_reason] ||
            (inventory ? 'The inventory workspace did not process that scan.' : 'The till did not add that scan.'),
        });
        beep([[220, 0, 140]]);
        vibrate([60, 40, 60]);
      } else if (settled?.status === 'EXPIRED') {
        setLastResult({
          kind: 'error',
          message: inventory
          ? 'That scan expired before the workspace answered. Nothing was processed — scan it again if still needed.'
          : 'That scan expired before the till answered. It was not added — scan it again if it is still needed.',
        });
      } else {
        setLastResult({
          kind: 'error',
          message: inventory
          ? 'No answer from the inventory workspace yet. Check its waiting scans before scanning again.'
          : 'No answer from the till yet. The scan may not have been added — check the till screen before scanning it again.',
        });
      }
    } catch (error) {
      if (isAuthFailure(error)) {
        handleRevoked();
        return;
      }
      // A submit that never reached the server (or whose answer was lost
      // beyond the poll window) is NOT retried automatically: replaying it
      // later could land it in a different sale. The cashier scans again.
      setLastResult({
        kind: 'error',
        message: 'That scan was not sent. Reconnect and scan it again — it was not queued.',
      });
      beep([[220, 0, 140]]);
      vibrate([60, 40, 60]);
    } finally {
      if (mountedRef.current) setSending(false);
    }
  }, [beep, handleRevoked, session?.mode, vibrate]);

  const queueScan = useCallback((barcode, barcodeFormat) => {
    queueRef.current = queueRef.current
      .then(() => processScan(barcode, barcodeFormat))
      .catch(() => {});
  }, [processScan]);

  const stopCamera = useCallback(() => {
    try {
      controlsRef.current?.stop();
    } catch { /* ignore */ }
    controlsRef.current = null;
    cameraRunningRef.current = false;
    setCameraRunning(false);
    setTorchOn(false);
    releaseWakeLock();
  }, [releaseWakeLock]);

  useEffect(() => () => {
    mountedRef.current = false;
    try {
      controlsRef.current?.stop();
    } catch { /* ignore */ }
    releaseWakeLock();
  }, [releaseWakeLock]);

  // Rearm the locked code when it has left the frame (see mobileScanner).
  useEffect(() => {
    if (!cameraRunning) return undefined;
    const timer = setInterval(() => {
      guardRef.current.tick();
    }, 300);
    return () => clearInterval(timer);
  }, [cameraRunning]);

  const listDevices = useCallback(async () => {
    try {
      if (typeof BrowserMultiFormatReader.listVideoInputDevices === 'function') {
        return await BrowserMultiFormatReader.listVideoInputDevices();
      }
    } catch { /* fall through */ }
    try {
      const all = await navigator.mediaDevices.enumerateDevices();
      return all.filter((device) => device.kind === 'videoinput');
    } catch {
      return [];
    }
  }, []);

  const pickDevice = useCallback((list, preferredId) => {
    if (!list.length) return null;
    if (preferredId) {
      const preferred = list.find((device) => device.deviceId === preferredId);
      if (preferred) return preferred;
    }
    const rear = list.find((device) => /back|rear|environment/i.test(device.label || ''));
    if (rear) return rear;
    const notFront = list.find((device) => !/front|face|user/i.test(device.label || ''));
    return notFront || list[0];
  }, []);

  const startCamera = useCallback(async (preferredDeviceId) => {
    if (!secure) {
      setCameraError('Camera access needs a secure connection. Open this page over HTTPS, or through Tailscale HTTPS, then try again.');
      return;
    }
    ensureAudio();
    setStarting(true);
    setCameraError('');
    try {
      controlsRef.current?.stop();
    } catch { /* ignore */ }
    try {
      if (!readerRef.current) {
        const hints = new Map();
        hints.set(DecodeHintType.POSSIBLE_FORMATS, SCAN_FORMATS);
        hints.set(DecodeHintType.TRY_HARDER, true);
        readerRef.current = new BrowserMultiFormatReader(hints, {
          delayBetweenScanAttempts: 250,
        });
      }
      const list = await listDevices();
      const chosen = pickDevice(list, preferredDeviceId);
      if (list.length) {
        setDevices(list);
        deviceIndexRef.current = Math.max(0, list.findIndex((d) => d.deviceId === chosen?.deviceId));
      }
      const controls = await readerRef.current.decodeFromVideoDevice(
        chosen?.deviceId,
        videoRef.current,
        (result) => {
          if (!result || !mountedRef.current) return;
          const text = result.getText();
          const verdict = guardRef.current.consider(text);
          if (!verdict.accepted) return;
          queueScan(verdict.barcode, formatName(result.getBarcodeFormat()));
        },
      );
      controlsRef.current = controls;
      cameraRunningRef.current = true;
      setCameraRunning(true);
      acquireWakeLock();
      // Torch capability comes from the live track, when the phone has one.
      try {
        const stream = videoRef.current?.srcObject;
        const track = stream?.getVideoTracks?.()[0];
        const capabilities = track?.getCapabilities?.();
        setTorchSupported(Boolean(capabilities?.torch));
      } catch {
        setTorchSupported(false);
      }
    } catch (error) {
      setCameraError(describeCameraError(error));
      setCameraRunning(false);
      cameraRunningRef.current = false;
    } finally {
      setStarting(false);
    }
  }, [acquireWakeLock, ensureAudio, listDevices, pickDevice, queueScan, secure]);

  const switchCamera = async () => {
    if (devices.length < 2) return;
    const nextIndex = (deviceIndexRef.current + 1) % devices.length;
    deviceIndexRef.current = nextIndex;
    guardRef.current.rearm();
    await startCamera(devices[nextIndex].deviceId);
  };

  const toggleTorch = async () => {
    try {
      const stream = videoRef.current?.srcObject;
      const track = stream?.getVideoTracks?.()[0];
      if (!track) return;
      const next = !torchOn;
      await track.applyConstraints({ advanced: [{ torch: next }] });
      setTorchOn(next);
    } catch {
      setTorchSupported(false);
      setTorchOn(false);
    }
  };

  const submitManual = (event) => {
    event.preventDefault();
    const checked = validateBarcode(manualBarcode, '');
    if (!checked.ok) {
      setLastResult({ kind: 'error', message: checked.error });
      return;
    }
    guardRef.current.acceptManual(checked.barcode);
    setManualBarcode('');
    queueScan(checked.barcode, '');
  };

  /* ---------------- render ---------------- */

  if (phase === 'connecting') {
    return (
      <main className="mobile-scanner">
        <section className="mobile-scanner-card" role="status">
          <Smartphone size={36} aria-hidden="true" />
          <h1>Connecting to ZenPOS…</h1>
        </section>
      </main>
    );
  }

  if (phase !== 'ready') {
    return (
      <main className="mobile-scanner">
        <section className="mobile-scanner-card">
          <ScanBarcode size={36} aria-hidden="true" />
          <h1>{phase === 'revoked' ? 'Phone disconnected' : 'Pair phone scanner'}</h1>
          <p>
            Scan the QR code shown on the cashier terminal or inventory workspace,
            or paste its pairing link or code below.
          </p>
          {phase === 'revoked' && lastResult && (
            <p role="alert" className="mobile-scanner-alert">{lastResult.message}</p>
          )}
          {pairingError && <p role="alert" className="mobile-scanner-alert">{pairingError}</p>}
          {!secure && (
            <p role="alert" className="mobile-scanner-alert">
              The camera needs HTTPS on this phone. Open ZenPOS over HTTPS — for a
              local install, through Tailscale HTTPS — then pair again.
            </p>
          )}
          <form onSubmit={(event) => { event.preventDefault(); claimPairing(pairingInput); }}>
            <label htmlFor="scanner-pairing-input">Pairing link or code</label>
            <input
              id="scanner-pairing-input"
              value={pairingInput}
              onChange={(event) => setPairingInput(event.target.value)}
              placeholder="https://…/scanner?pair=…"
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
            />
            <button type="submit" className="mobile-scanner-primary">
              <Smartphone size={20} /> Connect phone
            </button>
          </form>
        </section>
      </main>
    );
  }

  const inventory = session?.mode && session.mode !== 'CHECKOUT';

  return (
    <main className="mobile-scanner mobile-scanner--ready">
      <header className="mobile-scanner-status">
        <span className={`mobile-scanner-dot mobile-scanner-dot--${connection}`} aria-hidden="true" />
        <span role="status">
          {inventory
            ? `${session.branch_name || 'Inventory'} · ${session.mode.replace(/_/g, ' ')}`
            : session?.till_name ? `Till ${session.till_name}` : 'Paired with the till'}
          {connection === 'reconnecting' ? ' · reconnecting…' : ''}
          {connection === 'connected' ? ' · connected' : ''}
        </span>
        <button type="button" className="mobile-scanner-disconnect" onClick={disconnect}>
          <Unplug size={16} /> Disconnect
        </button>
      </header>

      <section
        className={`mobile-scanner-viewport${lastResult?.kind === 'success' ? ' is-success' : ''}${lastResult?.kind === 'error' ? ' is-error' : ''}`}
        aria-label="Camera scanner"
      >
        {/* ZXing renders the camera stream into this element. */}
        <video ref={videoRef} className="mobile-scanner-video" playsInline muted aria-label="Camera preview" />
        {cameraRunning ? (
          <div className="mobile-scanner-frame" aria-hidden="true">
            <span className="mobile-scanner-corner corner-tl" />
            <span className="mobile-scanner-corner corner-tr" />
            <span className="mobile-scanner-corner corner-bl" />
            <span className="mobile-scanner-corner corner-br" />
            <span className="mobile-scanner-line" />
          </div>
        ) : (
          <div className="mobile-scanner-placeholder">
            {cameraError ? <AlertTriangle size={34} aria-hidden="true" /> : <VideoOff size={34} aria-hidden="true" />}
          </div>
        )}
      </section>

      {cameraError && <p role="alert" className="mobile-scanner-alert">{cameraError}</p>}
      {!secure && (
        <p role="alert" className="mobile-scanner-alert">
          Camera needs HTTPS. Open this page through Tailscale HTTPS or your HTTPS address.
        </p>
      )}

      <section className="mobile-scanner-last" aria-live="polite">
        {lastResult ? (
          <p className={`mobile-scanner-result is-${lastResult.kind}`} role="status">
            {lastResult.kind === 'success'
              ? <CheckCircle2 size={20} aria-hidden="true" />
              : lastResult.kind !== 'sending' ? <AlertTriangle size={20} aria-hidden="true" /> : null}
            <span>{lastResult.message}</span>
          </p>
        ) : (
          <p role="status">{inventory
            ? `Point the camera at a barcode for ${session.operation || 'the inventory operation'}.`
            : 'Point the camera at a barcode to add it to the sale.'}</p>
        )}
        <dl>
          <div>
            <dt>Last scanned</dt>
            <dd>{lastBarcode || '—'}</dd>
          </div>
          <div>
            <dt>{inventory ? 'Last completed' : 'Last added'}</dt>
            <dd>{lastAdded ? `${lastAdded.name} (${lastAdded.barcode})` : '—'}</dd>
          </div>
        </dl>
        {sending && <p role="status">Waiting for {inventory ? 'the inventory workspace' : 'the till'}…</p>}
      </section>

      {manualVisible && (
        <form className="mobile-scanner-manual" onSubmit={submitManual}>
          <label htmlFor="scanner-manual-barcode">Barcode (type it if the camera cannot read it)</label>
          <span>
            <input
              id="scanner-manual-barcode"
              value={manualBarcode}
              onChange={(event) => setManualBarcode(event.target.value)}
              placeholder="e.g. 0012345678905"
              inputMode="text"
              autoComplete="off"
              autoCapitalize="characters"
              spellCheck={false}
            />
            <button type="submit" className="mobile-scanner-primary">
              {inventory ? 'Send to workspace' : 'Send to till'}
            </button>
          </span>
        </form>
      )}

      <footer className="mobile-scanner-controls">
        {!cameraRunning ? (
          <button type="button" className="mobile-scanner-primary mobile-scanner-start" onClick={() => startCamera()} disabled={starting}>
            <Camera size={22} /> {starting ? 'Starting camera…' : cameraError ? 'Try camera again' : 'Start camera'}
          </button>
        ) : (
          <button type="button" className="mobile-scanner-control" onClick={stopCamera}>
            <VideoOff size={22} /> Stop camera
          </button>
        )}
        <button
          type="button"
          className="mobile-scanner-control"
          onClick={toggleTorch}
          disabled={!cameraRunning || !torchSupported}
          aria-pressed={torchOn}
          title={torchSupported ? 'Toggle flashlight' : 'Flashlight is not supported on this camera'}
        >
          {torchOn ? <Flashlight size={22} /> : <FlashlightOff size={22} />}
          {torchOn ? 'Flash on' : 'Flash'}
        </button>
        <button
          type="button"
          className="mobile-scanner-control"
          onClick={switchCamera}
          disabled={!cameraRunning || devices.length < 2}
          title="Switch camera"
        >
          <RefreshCw size={22} /> Switch
        </button>
        <button
          type="button"
          className="mobile-scanner-control"
          onClick={() => { guardRef.current.rearm(); setLastResult({ kind: 'sending', message: 'Ready — scan the same item again.' }); }}
          disabled={!cameraRunning}
        >
          <ScanBarcode size={22} /> Scan again
        </button>
        <button
          type="button"
          className="mobile-scanner-control"
          aria-pressed={manualVisible}
          onClick={() => setManualVisible((visible) => !visible)}
        >
          <Keyboard size={22} /> Type code
        </button>
      </footer>
      {cameraRunning && devices.length < 2 && (
        <p className="mobile-scanner-note">
          <Video size={14} aria-hidden="true" /> One camera found. Flashlight appears here when this phone’s camera supports it.
        </p>
      )}
    </main>
  );
}
