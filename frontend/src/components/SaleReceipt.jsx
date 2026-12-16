import React, { useEffect, useRef, useState } from 'react';
import api, { apiError } from '../services/api';

/** Persisted server-rendered receipt, inline: no popup or new browser window. */
export default function SaleReceipt({ saleId, onClose }) {
  const frame = useRef(null);
  const [html, setHtml] = useState('');
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [retry, setRetry] = useState(0);
  const [paper, setPaper] = useState('80mm');

  useEffect(() => {
    let active = true;
    setHtml('');
    setError('');
    setLoaded(false);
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

  const print = () => {
    try {
      frame.current.contentWindow.focus();
      frame.current.contentWindow.print();
    } catch {
      setError('Browser printing is unavailable. Check your browser print permissions and printer setup.');
    }
  };

  return (
    <section className="panel my-4 p-4" aria-label="Saved sales receipt">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3"><h2 className="font-bold text-white">Saved receipt</h2><label className="flex items-center gap-2 text-sm text-slate-300">Paper<select className="input" value={paper} onChange={(event) => setPaper(event.target.value)}><option value="58mm">58 mm</option><option value="80mm">80 mm</option></select></label></div>
        <div className="flex gap-2">
          <button className="btn-primary" disabled={!loaded} onClick={print}>Print receipt</button>
          {onClose && <button className="btn-secondary" onClick={onClose}>Close receipt</button>}
        </div>
      </div>
      {error && <div role="alert" className="mb-3 text-red-300">{error} <button className="underline" onClick={() => setRetry((value) => value + 1)}>Retry</button></div>}
      {!html && !error && <p role="status">Loading saved receipt…</p>}
      {html && <iframe
        ref={frame}
        title={`${paper} sales receipt`}
        srcDoc={html}
        sandbox="allow-same-origin allow-modals"
        onLoad={() => setLoaded(true)}
        className={`mx-auto h-[560px] w-full ${paper === "58mm" ? "max-w-[250px]" : "max-w-[340px]"} border-0 bg-white`}
      />}
      <p className="mt-3 text-xs text-slate-400">Choose the matching paper width and no margins in the print dialog. This sales receipt does not by itself establish fiscal compliance.</p>
    </section>
  );
}
