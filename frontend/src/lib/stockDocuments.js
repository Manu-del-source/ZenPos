// Stock worksheets are deliberately separate from posted documents: printing
// a sheet must never imply that inventory has been changed.
export const unwrap = data => Array.isArray(data) ? data : data?.results || [];
export const barcodeList = item => {
  const codes = item?.product_barcodes ?? item?.barcodes ?? [];
  return codes.map(code => typeof code === 'string' ? code : code?.barcode).filter(Boolean);
};
export const skuFor = item => item?.product_sku ?? item?.sku ?? '';
export const unitFor = item => item?.product_unit ?? item?.unit_abbreviation ?? '—';
export const codeFor = item => barcodeList(item)[0] || skuFor(item) || '—';
export const matchesCode = (item, code) => {
  const needle = String(code || '').trim();
  return Boolean(needle) && (barcodeList(item).includes(needle) ||
    (skuFor(item) && skuFor(item).toLowerCase() === needle.toLowerCase()));
};
export const eligibleProduct = (product, branch) => product?.id &&
  product.is_active !== false && product.track_inventory !== false &&
  (!branch?.organization || String(product.organization) === String(branch.organization));
export const today = () => {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Africa/Nairobi', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date());
  const get = type => parts.find(part => part.type === type)?.value;
  return [get('year'), get('month'), get('day')].join('-');
};
export const quantity = value => value === '' || value == null ? '' :
  Number(value).toLocaleString('en-KE', { maximumFractionDigits: 3, useGrouping: false });
export const money = value => value === '' || value == null ? '' :
  Number(value).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const dateTime = value => value ? new Date(value).toLocaleString('en-KE', { timeZone: 'Africa/Nairobi' }) : '';
const productName = item => item.product_name || item.name || '';
const signatures = ['Prepared / counted by', 'Checked by', 'Manager / supervisor'];
const rowsWithNumber = rows => rows.map((row, i) => [i + 1, ...row]);
const column = (name, width, right = false) => ({ name, width, right });
const receiptFields = record => [
  ['Branch', record.branch_name], ['Supplier', record.supplier_name],
  ['Purchase order', record.purchase_order_number], ['Delivery note', record.delivery_note || ''],
  ['Received date', record.received_date || today()],
  ['GRN number', record.number || 'Not yet assigned'],
];

export function receivingWorksheet(record) {
  return {
    title: 'Goods receiving worksheet',
    organizationName: record.organization_name,
    reference: record.purchase_order_number,
    status: 'WORKSHEET — NOT POSTED',
    description: 'Check each delivery against the order. Write actual accepted quantities and any damage or shortages; then enter the verified quantities in ZenPOS.',
    fields: receiptFields(record),
    columns: [column('#', '5%'), column('Barcode / SKU', '17%'), column('Product', '24%'),
      column('Unit', '8%'), column('Expected', '11%', true), column('Actual', '12%', true),
      column('Rejected / remarks', '23%')],
    rows: rowsWithNumber((record.lines || []).map(line => [
      codeFor(line), productName(line), unitFor(line), quantity(line.quantity_outstanding), '', '',
    ])),
    notes: record.notes || '',
    signatures: ['Received by', 'Checked by', 'Supplier / driver'],
  };
}

export function goodsReceipt(record) {
  const posted = record.status === 'POSTED';
  return {
    title: 'Goods received note',
    organizationName: record.organization_name,
    reference: record.number || 'Draft',
    status: posted ? 'POSTED — INVENTORY UPDATED' : (record.status || 'DRAFT') + ' — NOT POSTED',
    description: posted ? 'Recorded delivery quantities. Retain with the supplier delivery note.' : 'Unposted or cancelled record; not proof that stock was added.',
    fields: [...receiptFields(record), ['Received by', record.received_by_name], ['Posted by', record.posted_by_name],
      ['Posted at', dateTime(record.posted_at)]],
    columns: [column('#', '4%'), column('Barcode / SKU', '15%'), column('Product', '23%'), column('Unit', '7%'),
      column('Ordered', '10%', true), column('Received', '10%', true), column('Cost (KES)', '14%', true),
      column('Total (KES)', '17%', true)],
    rows: rowsWithNumber((record.lines || []).map(line => [
      codeFor(line), productName(line), unitFor(line), quantity(line.ordered_quantity), quantity(line.quantity_received),
      money(line.unit_cost), money(line.line_total ?? Number(line.quantity_received) * Number(line.unit_cost)),
    ])),
    total: ['Total received value (KES)', money(record.total_cost)],
    notes: record.notes || '',
    signatures: ['Received by', 'Checked by', 'Authorized by'],
  };
}

export function purchaseOrderDocument(record) {
  return {
    title: 'Purchase order',
    organizationName: record.organization_name,
    reference: record.number,
    status: record.status,
    description: 'Supplier order record. Receiving is recorded separately.',
    fields: [['Order number', record.number], ['Supplier', record.supplier_name], ['Branch', record.branch_name],
      ['Created', dateTime(record.created_at)], ['Expected date', record.expected_date]],
    columns: [column('#', '5%'), column('Barcode / SKU', '20%'), column('Product', '29%'), column('Unit', '8%'),
      column('Ordered', '10%', true), column('Cost (KES)', '14%', true), column('Total (KES)', '14%', true)],
    rows: rowsWithNumber((record.lines || []).map(line => [
      codeFor(line), productName(line), unitFor(line), quantity(line.quantity), money(line.unit_cost), money(line.line_total),
    ])),
    total: ['Total order value (KES)', money(record.total_cost)],
    notes: record.notes || '', signatures: ['Prepared by', 'Approved by', 'Supplier'],
  };
}

export function stockCountWorksheet({ branchName, organizationName, lines = [], notes = '' }) {
  const products = lines.map(line => [codeFor(line), productName(line), unitFor(line), '', '']);
  // A blank sheet can be used on a shelf before the operator knows product IDs.
  // A selected-product sheet never includes book stock or pre-filled counts.
  const rows = products.length ? products : Array.from({ length: 18 }, () => ['', '', '', '', '']);
  return {
    title: 'Physical stock count sheet',
    organizationName,
    reference: branchName,
    status: 'BLIND COUNT — NOT POSTED',
    description: 'Count physical stock in the stated inventory unit. Enter observed quantities in the blank column, including zero only when verified. Leave unchecked products blank.',
    fields: [['Branch', branchName], ['Count date', today()], ['Counted by', ''], ['Area / shelf', '']],
    columns: [column('#', '6%'), column('Barcode / SKU', '22%'), column('Product', '31%'),
      column('Unit', '9%'), column('Physical count', '16%'), column('Remarks', '16%')],
    rows: rowsWithNumber(rows), notes, signatures,
  };
}

export function postedStockCount(record) {
  const lines = record.lines || [];
  const corrected = lines.filter(line => Number(line.variance) !== 0).length;
  const varianceValue = lines.reduce((sum, line) => sum + Number(line.variance_cost || 0), 0);
  return {
    title: 'Stock count report',
    organizationName: record.organization_name,
    reference: record.number,
    status: 'POSTED — INVENTORY UPDATED',
    description: 'Recorded physical quantities and correcting variances for this branch. This is a posted record, not a new count.',
    fields: [['Count number', record.number], ['Branch', record.branch_name],
      ['Counted at', dateTime(record.counted_at)], ['Counted by', record.counted_by_name]],
    columns: [column('#', '4%'), column('Barcode / SKU', '15%'), column('Product', '22%'), column('Unit', '7%'),
      column('Variance reason', '19%'), column('Book', '11%', true), column('Counted', '11%', true), column('Variance', '11%', true)],
    rows: rowsWithNumber(lines.map(line => [
      codeFor(line), productName(line), unitFor(line), line.variance_reason || '—',
      quantity(line.book_quantity), quantity(line.counted_quantity), quantity(line.variance),
    ])),
    total: [`${corrected} corrected lines · net variance value (KES)`, money(varianceValue)],
    notes: record.notes || '', signatures: ['Counted by', 'Reviewed by', 'Manager / supervisor'],
  };
}

const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));

// Local, dependency-free A4 document; all record strings are escaped. The
// browser can print it or save an actual PDF via its normal print dialog.
export function renderStockDocument(document) {
  const esc = escapeHTML;
  const { columns, rows } = document;
  return `<!doctype html><html lang="en"><head><meta charset="UTF-8">
<title>${esc(document.title)} – ${esc(document.reference)}</title>
<style>
@page { size: A4 landscape; margin: 12mm; }
* { box-sizing: border-box; }
html { color: #181818; background: white; font: 11px/1.4 Arial, sans-serif; }
body { margin: 0; padding: 10mm; }
@media print { body { padding: 0; } }
header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; border-bottom: 2px solid #242424; padding-bottom: 10px; margin-bottom: 12px; }
.brand { font-size: 14px; font-weight: 800; letter-spacing: .07em; }
h1 { font-size: 22px; line-height: 1.15; margin: 4px 0 0; }
.status { border: 1px solid #333; padding: 6px 9px; font-size: 10px; font-weight: 700; max-width: 43%; overflow-wrap: anywhere; }
p { margin: 8px 0; }
.meta { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 6px 14px; margin: 10px 0 12px; }
.field { display: flex; flex-direction: column; min-width: 0; }
.field b { font-size: 9px; text-transform: uppercase; color: #333; }
.field span { display: block; min-height: 18px; border-bottom: 1px solid #bcbcbc; white-space: pre-wrap; overflow-wrap: anywhere; }
table { border-collapse: collapse; width: 100%; table-layout: fixed; }
thead { display: table-header-group; }
th, td { border: 1px solid #8e8e8e; vertical-align: top; text-align: left; padding: 5px 6px; white-space: pre-wrap; overflow-wrap: anywhere; }
th { font-size: 10px; background: #efefef; }
td { height: 24px; }
tr { break-inside: avoid; page-break-inside: avoid; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
.footer { break-inside: avoid; page-break-inside: avoid; }
.total { text-align: right; margin: 10px 0; font-weight: bold; font-size: 12px; }
.notes { min-height: 24px; white-space: pre-wrap; overflow-wrap: anywhere; }
.signatures { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 28px; margin-top: 24px; }
.signature { border-top: 1px solid #333; padding-top: 4px; }
@media screen and (max-width: 600px) { body { padding: 12px; min-width: 690px; } }
</style></head><body>
<header><div><div class="brand">${esc(document.organizationName || "ZENPOS")}</div><h1>${esc(document.title)}</h1></div>
<div class="status">${esc(document.status)}</div></header>
<div class="meta">${document.fields.map(([name, value]) => `<div class="field"><b>${esc(name)}</b><span>${esc(value)}</span></div>`).join('')}</div>
<p>${esc(document.description)}</p>
<table><colgroup>${columns.map(col => `<col style="width:${esc(col.width)}">`).join('')}</colgroup>
<thead><tr>${columns.map(col => `<th${col.right ? ' class="num"' : ''}>${esc(col.name)}</th>`).join('')}</tr></thead>
<tbody>${rows.map(row => `<tr>${columns.map((col, i) => `<td${col.right ? ' class="num"' : ''}>${esc(row[i])}</td>`).join('')}</tr>`).join('')}</tbody></table>
<div class="footer">
${document.total ? `<div class="total">${esc(document.total[0])}: ${esc(document.total[1])}</div>` : ''}
<p class="notes"><b>Notes:</b> ${esc(document.notes)}</p>
<div class="signatures">${document.signatures.map(name => `<div class="signature">${esc(name)} / date</div>`).join('')}</div>
</div></body></html>`;
}
