import React, { useRef, useState } from 'react';
import { Printer, X } from 'lucide-react';
import { renderStockDocument } from '../lib/stockDocuments';

export default function StockPrintPreview({ document, onClose }) {
  const frame = useRef(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState('');
  const print = () => {
    try {
      frame.current.contentWindow.focus();
      frame.current.contentWindow.print();
    } catch {
      setError('Printing is unavailable in this browser. Check print permissions or use a desktop browser.');
    }
  };
  return (
    <div className="stock-print-overlay" role="dialog" aria-modal="true" aria-label={document.title}>
      <section className="stock-print-panel">
        <header className="stock-print-toolbar">
          <div><h2>{document.title}</h2><p>A4 landscape · choose a printer or Save as PDF in the print dialog.</p></div>
          <div className="stock-actions">
            <button type="button" className="stock-primary" onClick={print} disabled={!loaded}><Printer size={16} /> Print / Save PDF</button>
            <button type="button" className="stock-button" onClick={onClose}><X size={16} /> Close</button>
          </div>
        </header>
        {error && <p role="alert" className="stock-error">{error}</p>}
        <iframe ref={frame} title={document.title} srcDoc={renderStockDocument(document)}
          sandbox="allow-same-origin allow-modals" onLoad={() => setLoaded(true)} />
      </section>
    </div>
  );
}
