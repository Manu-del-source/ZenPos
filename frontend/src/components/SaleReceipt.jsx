import React, { useEffect, useRef, useState } from 'react';
import api, { apiError } from '../services/api';

/** Persisted server-rendered receipt, inline: no popup or new browser window. */
export default function SaleReceipt({ saleId, onClose, paper: selectedPaper, onPaperChange }) {
  const frame = useRef(null);
  const [html, setHtml] = useState('');
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [height, setHeight] = useState(null);
  const [retry, setRetry] = useState(0);
  const [localPaper, setLocalPaper] = useState('80mm');
  const paper = selectedPaper ?? localPaper;
  const setPaper = onPaperChange ?? setLocalPaper;

  useEffect(() => {
    let active = true;
    setHtml('');
    setError('');
    setLoaded(false);
    setHeight(null);
    api.get(`/sales/${saleId}/receipt/?paper=${paper}`, { responseType: 'text' })
      .then(({ data }) => {
        if (typeof data !== 'string' || !data.trim()) throw new Error('Empty receipt response.');
        if (active) setHtml(data);
      })
      .catch((err) => {
        if (active) setError(apiError(err, 'Could not retrieve the saved receipt.'));
      });
    return () => { active = false; };
  }, [saleId, paper, retry]);

  // Measure the receipt body, not the iframe viewport. Long receipts scroll
  // inside the preview, while printing still uses the entire saved document.
  useEffect(() => {
    if (!loaded) return;
    const body = frame.current?.contentDocument?.body;
    if (!body) return;
    const measure = () => setHeight(body.offsetHeight);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(body);
    return () => observer.disconnect();
  }, [loaded]);

  const print = () => {
    try {
      frame.current.contentWindow.focus();
      frame.current.contentWindow.print();
    } catch {
      setError('Browser printing is unavailable. Check your browser print permissions and printer setup.');
    }
  };

  return (
    <section className={`panel min-w-0 p-4 sm:p-5 ${onClose ? 'my-4' : ''}`} aria-label="Saved sales receipt">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="panel-title">Saved receipt</h2>
          <label className="flex items-center gap-2 text-sm">Paper
            <select className="input !w-auto !px-2 !py-2" value={paper} onChange={(event) => setPaper(event.target.value)}>
              <option value="58mm">58 mm</option>
              <option value="80mm">80 mm</option>
            </select>
          </label>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn-secondary !py-2" disabled={!loaded} onClick={print}>Print receipt</button>
          {onClose && <button className="btn-secondary" onClick={onClose}>Close receipt</button>}
        </div>
      </div>
      {error && <div role="alert" className="mb-3 text-red-700">{error} <button className="underline" onClick={() => setRetry((value) => value + 1)}>Retry</button></div>}
      {!html && !error && <p role="status">Loading saved receipt…</p>}
      {html && <iframe
        ref={frame}
        title={`${paper} sales receipt`}
        srcDoc={html}
        sandbox="allow-same-origin allow-modals"
        onLoad={() => setLoaded(true)}
        style={{ height: height || undefined }}
        className="block h-80 max-h-[min(52dvh,28rem)] w-full rounded-lg border-0 bg-stone-100"
      />}
      <p className="mt-3 text-xs text-stone-600">For browser printing, match the paper width and choose no margins. This sales receipt does not by itself establish fiscal compliance.</p>
    </section>
  );
}
