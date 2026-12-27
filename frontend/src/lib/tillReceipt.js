export function tillText(r) {
  const amount = n => Number(n).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const line = (label, value) => label + ' ' + String(value).padStart(Math.max(1, 31 - label.length));
  const money = (label, value) => line(label, amount(value));
  const date = value => value.slice(0, 16).replace('T', ' ');
  return [
    r.organization, r.branch, r.till, 'TILL Z-REPORT · ' + r.currency, r.reference,
    'Cashier ' + r.cashier, ...(r.employee ? ['Employee ID ' + r.employee] : []),
    'Closed by ' + r.closed_by, 'Opened ' + date(r.opened), 'Closed ' + date(r.closed),
    '-------- SALES --------', line('Paid sales', r.transactions),
    ...r.quantities.map(([unit, qty]) => line('Sold (' + unit + ')', Number(qty))),
    money('Gross incl. tax', r.gross), money('Discounts', r.discounts),
    money('Tax included', r.tax), money('Returns', r.returns), money('NET SALES', r.net),
    '--- RECEIPTS BEFORE REFUNDS ---', money('Cash', r.cash), money('Card', r.card),
    money('M-Pesa', r.mpesa), money('  Manual', r.manual_mpesa), money('  API', r.api_mpesa),
    money('TOTAL RECEIVED', r.received),
    '------- DRAWER -------', money('Opening float', r.opening), money('Cash entries', r.drawer_in),
    money('Less cards', r.card), money('Refunds / voids', r.drawer_refunds),
    money('Other cash in', r.manual_in), money('Other cash out', r.manual_out), money('Cash drops', r.drops),
    '----- EXCLUDING FLOAT -----', money('Expected', r.expected), money('Counted', r.actual),
    money('Variance', r.variance), money('SHORTAGE', r.shortage), money('EXCESS', r.excess),
    'STATUS  ' + r.status, '------- ACTIVITY -------', line('Voids', r.voids),
    money('Voided value', r.void_total), line('Refunds', r.refunds), line('Unsettled sales', r.unsettled),
    ...(r.held_here != null ? [line('Held in this tab', r.held_here)] : []),
    ...r.mpesa_exceptions.map(([status, count, value]) => money('M-Pesa ' + status + ' x' + count, value)),
    ...(r.notes ? ['Notes ' + r.notes] : []), '--------- TILL CLOSED ---------',
  ].join('\n');
}

export function printTill(report) {
  const frame = document.createElement('iframe');
  frame.style.cssText = 'position:fixed;width:1px;height:1px;opacity:0;pointer-events:none';
  document.body.appendChild(frame);
  const doc = frame.contentDocument;
  const style = doc.createElement('style');
  style.textContent = '@page{margin:2mm}body{margin:0}pre{font:9pt/1.3 monospace;white-space:pre-wrap;overflow-wrap:anywhere;color:black}';
  doc.head.appendChild(style);
  const pre = doc.createElement('pre');
  pre.textContent = tillText(report);
  doc.body.appendChild(pre);
  frame.contentWindow.onafterprint = () => frame.remove();
  frame.contentWindow.print();
  setTimeout(() => frame.remove(), 120000);
}
