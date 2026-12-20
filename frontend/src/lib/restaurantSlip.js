// The payment slip is a reference, never the source of the amount due.
// ZenPOS order numbers are R- followed by ten hex characters. Use the
// revision as the suffix so an amended order needs a freshly printed slip.
// A cashier split increments the revision once without changing the ordered
// items. All guests can still use the original paper bill after that split.
export const slipCode = order =>
  order.order_number.replace(/^R-/, '') + '-' + (order.billing?.split ? order.revision - 1 : order.revision);

export function parseSlip(value) {
  // PDF readers can insert spaces between the characters under the barcode.
  const match = /^(?:R-)?([A-F0-9]{10})-(\d{1,10})$/.exec(value.replace(/\s+/g, '').toUpperCase());
  return match ? { number: 'R-' + match[1], revision: Number(match[2]) } : null;
}

export const printableSlip = order =>
  order.status === 'SERVED' && order.billing?.status === 'UNBILLED' && !order.billing.split &&
  Number(order.total_amount) > 0 && order.items.some(item => item.preparation_status !== 'CANCELLED') &&
  Boolean(parseSlip(slipCode(order)));
