import { describe, expect, it } from 'vitest';
import { barcodeList, eligibleProduct, goodsReceipt, matchesCode, postedStockCount, purchaseOrderDocument,
  receivingWorksheet, renderStockDocument, stockCountWorksheet } from './stockDocuments';

const line = { product_name: '<script>alert(1)</script>', product_sku: 'RICE-01',
  product_barcodes: ['001234', '005678'], product_unit: 'kg',
  quantity_outstanding: '12.500', ordered_quantity: '20.000', quantity_received: '5.250',
  unit_cost: '100.00', line_total: '525.00' };
describe('stock paperwork', () => {
  it('matches an exact barcode without dropping leading zeroes and supports SKU', () => {
    expect(barcodeList({ barcodes: [{ barcode: '001234' }] })).toEqual(['001234']);
    expect(matchesCode(line, '001234')).toBe(true);
    expect(matchesCode(line, '1234')).toBe(false);
    expect(matchesCode(line, 'rice-01')).toBe(true);
    expect(matchesCode(line, 'rice')).toBe(false);
    expect(matchesCode(line, '005678')).toBe(true);
  });
  it('only loads active tracked products belonging to the selected organization', () => {
    const branch = { organization: 'tenant-1' };
    expect(eligibleProduct({ id: 'p1', organization: 'other' }, branch)).toBe(false);
    expect(eligibleProduct({ id: 'p1', organization: 'tenant-1', track_inventory: false }, branch)).toBe(false);
    expect(eligibleProduct({ id: 'p1', organization: 'tenant-1', is_active: false }, branch)).toBe(false);
    expect(eligibleProduct({ id: 'p1', organization: 'tenant-1', is_active: true, track_inventory: true }, branch)).toBe(true);
  });
  it('leaves actual received quantities blank on the receiving worksheet', () => {
    const doc = receivingWorksheet({ purchase_order_number: 'PO-001', lines: [line] });
    expect(doc.status).toContain('NOT POSTED');
    expect(doc.rows[0]).toEqual([1, '001234', line.product_name, 'kg', '12.5', '', '']);
    const html = renderStockDocument(doc);
    expect(html).toContain('@page { size: A4 landscape;');
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;');
    expect(html).not.toContain('<script>');
    expect(html).toContain('table-header-group');
  });
  it('uses saved server values in GRNs and marks drafts and cancellations as not posted', () => {
    const record = { number: 'GRN-01', status: 'POSTED', total_cost: '525.00', lines: [line] };
    const posted = goodsReceipt(record);
    expect(posted.status).toBe('POSTED — INVENTORY UPDATED');
    expect(posted.rows[0].slice(-3)).toEqual(['5.25', '100.00', '525.00']);
    expect(posted.total).toEqual(['Total received value (KES)', '525.00']);
    expect(goodsReceipt({ ...record, status: 'DRAFT' }).status).toContain('NOT POSTED');
    expect(goodsReceipt({ ...record, status: 'CANCELLED' }).status).toContain('NOT POSTED');
    expect(purchaseOrderDocument({ number: 'PO-01', status: 'APPROVED', lines: [] }).status).toBe('APPROVED');
  });
  it('prints a blind count sheet even when no products have been selected', () => {
    const blank = stockCountWorksheet({ branchName: 'Main', lines: [] });
    expect(blank.rows).toHaveLength(18);
    expect(blank.rows.every(row => row.slice(1).every(value => value === ''))).toBe(true);
    const selected = stockCountWorksheet({ branchName: 'Main', lines: [{ ...line, book_quantity: 99, counted_quantity: 42 }] });
    expect(selected.rows[0]).toEqual([1, '001234', line.product_name, 'kg', '', '']);
    expect(selected.columns.map(col => col.name)).not.toContain('Book');
  });
  it('includes actual book, count, and variance values only on the posted report', () => {
    const doc = postedStockCount({ number: 'CNT-01', branch_name: 'Main', lines: [
      { ...line, book_quantity: '4.25', counted_quantity: '0.00', variance: '-4.25' },
    ] });
    expect(doc.rows[0].slice(-3)).toEqual(['4.25', '0', '-4.25']);
    expect(doc.status).toContain('POSTED');
  });
});
