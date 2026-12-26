export const INVENTORY_MODES = [
  { value: 'STOCK_LOOKUP', label: 'Stock lookup', outcome: 'LOOKED_UP' },
  { value: 'PRICE_CHECKER', label: 'Price checker', outcome: 'LOOKED_UP' },
  { value: 'PRODUCT_REGISTRATION', label: 'Product registration', outcome: 'REGISTERED' },
  { value: 'GOODS_RECEIVING', label: 'Goods receiving', outcome: 'RECEIVED' },
  { value: 'STOCK_TAKE', label: 'Stock take', outcome: 'COUNTED' },
];

export const modeLabel = (mode) =>
  INVENTORY_MODES.find((item) => item.value === mode)?.label || 'Inventory workspace';

export const tabForMode = (mode) => {
  if (mode === 'PRODUCT_REGISTRATION') return 'register';
  if (mode === 'GOODS_RECEIVING') return 'receiving';
  if (mode === 'STOCK_TAKE') return 'count';
  return 'lookup';
};

export const emptyRegistration = () => ({
  name: '',
  sku: '',
  price: '',
  cost_price: '',
  pack_size: '',
  opening_quantity: '0',
  unit: '',
  category: '',
  brand: '',
  supplier: '',
  supplier_name: '',
  low_stock_threshold: '10',
  track_inventory: true,
  is_active: true,
  sale_by_weight: false,
  weighted_barcode_code: '',
  tax_rate: '',
});

export const emptyReceiving = () => ({
  supplier: '',
  purchase_order: '',
  grn: '',
  barcode: '',
  barcode_format: '',
  pack_type: 'UNIT',
  scanned_quantity: '1',
  units_per_pack: '1',
  quantity_damaged: '0',
  quantity_rejected: '0',
  unit_cost: '',
  invoice_reference: '',
  delivery_note: '',
  batch_number: '',
  expiry_date: '',
  notes: '',
});

export const registrationPayload = (form, barcode, branch, clientKey, metadata = {}) => ({
  barcode,
  barcode_format: form.barcode_format || '',
  name: form.name.trim(),
  sku: form.sku.trim(),
  price: String(form.price),
  cost_price: String(form.cost_price || '0'),
  pack_size: form.pack_size.trim(),
  opening_quantity: String(form.opening_quantity || '0'),
  branch: branch || null,
  unit: form.unit || null,
  category: form.category || null,
  brand: form.brand || null,
  supplier: form.supplier || null,
  supplier_name: form.supplier_name.trim(),
  low_stock_threshold: Number(form.low_stock_threshold || 0),
  track_inventory: Boolean(form.track_inventory),
  is_active: Boolean(form.is_active),
  sale_by_weight: Boolean(form.sale_by_weight),
  weighted_barcode_code: form.weighted_barcode_code.trim(),
  tax_rate: form.tax_rate || null,
  client_key: clientKey,
  source: 'react_workspace',
  metadata,
});

export const receiptPayload = (form, branch, clientKey) => ({
  branch,
  supplier: form.purchase_order ? null : form.supplier || null,
  purchase_order: form.purchase_order || null,
  grn: form.grn || null,
  barcode: form.barcode.trim(),
  barcode_format: form.barcode_format || '',
  pack_type: form.pack_type || 'UNIT',
  scanned_quantity: String(form.scanned_quantity || '1'),
  units_per_pack: form.pack_type === 'UNIT' ? '1' : String(form.units_per_pack || ''),
  // Damaged/rejected values are base units, not packs. The API converts the
  // scanned pack quantity before validating the accepted quantity.
  quantity_damaged: String(form.quantity_damaged || '0'),
  quantity_rejected: String(form.quantity_rejected || '0'),
  unit_cost: form.unit_cost === '' ? null : String(form.unit_cost),
  invoice_reference: form.invoice_reference.trim(),
  delivery_note: form.delivery_note.trim(),
  batch_number: form.batch_number.trim(),
  expiry_date: form.expiry_date || null,
  notes: form.notes.trim(),
  client_key: clientKey,
});

export const productIdFromReceipt = (grn, barcode) => {
  const lines = grn?.lines || [];
  const exact = lines.find((line) => line.source_barcode === barcode);
  if (exact?.product) return exact.product;
  const matching = lines.find((line) => (line.product_barcodes || []).includes(barcode));
  return matching?.product || null;
};

export const pairingUrl = (pairing) => {
  if (!pairing?.pairing_path) return '';
  const origin = typeof window !== 'undefined' && window.location?.origin
    ? window.location.origin
    : '';
  return `${origin}${pairing.pairing_path}`;
};

export const isPositiveNumber = (value, { allowZero = false } = {}) => {
  if (String(value ?? '').trim() === '') return false;
  const number = Number(value);
  return Number.isFinite(number) && (allowZero ? number >= 0 : number > 0);
};
