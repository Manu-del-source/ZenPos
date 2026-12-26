import { describe, expect, it } from 'vitest';
import { parseCsv, toCsv } from './csv';
import { emptyReceiving, receiptPayload, registrationPayload, emptyRegistration } from './intelligentScan';

describe('intelligent scan CSV', () => {
  it('parses BOM, CRLF, quoted commas and escaped quotes', () => {
    const rows = parseCsv('\uFEFFbarcode,name,note\r\n4006381333931,"Milk, 1L","said ""fresh"""\r\n');
    expect(rows).toEqual([{ barcode: '4006381333931', name: 'Milk, 1L', note: 'said "fresh"' }]);
  });

  it('round-trips quotes and neutralizes spreadsheet formulas', () => {
    const csv = toCsv(['name', 'note'], [['Milk, 1L', '=HYPERLINK("bad")']]);
    expect(csv).toContain('"Milk, 1L"');
    expect(csv).toContain("'=HYPERLINK(");
    expect(parseCsv(csv)[0].name).toBe('Milk, 1L');
  });

  it('rejects unclosed quotes and duplicate headers', () => {
    expect(() => parseCsv('name,note\n"Milk,note')).toThrow(/unclosed/);
    expect(() => parseCsv('name,name\nA,B')).toThrow(/unique/);
  });
});

describe('intelligent scan payloads', () => {
  it('uses one unit for UNIT even if a stale pack conversion remains in the form', () => {
    const form = { ...emptyReceiving(), pack_type: 'UNIT', units_per_pack: '99', supplier: 'supplier-1' };
    const payload = receiptPayload(form, 'branch-1', '00000000-0000-4000-8000-000000000001');
    expect(payload.units_per_pack).toBe('1');
    expect(payload.supplier).toBe('supplier-1');
  });

  it('preserves pack conversion and derives rather than duplicates PO supplier', () => {
    const form = {
      ...emptyReceiving(), pack_type: 'CARTON', scanned_quantity: '2', units_per_pack: '6',
      purchase_order: 'po-1', supplier: 'must-not-be-sent',
    };
    const payload = receiptPayload(form, 'branch-1', '00000000-0000-4000-8000-000000000001');
    expect(payload).toMatchObject({
      scanned_quantity: '2', units_per_pack: '6', purchase_order: 'po-1', supplier: null,
    });
  });

  it('includes the explicitly selected tax rate and stable registration key', () => {
    const form = { ...emptyRegistration(), name: 'Milk', price: '100', cost_price: '70', tax_rate: 'tax-1' };
    const key = '00000000-0000-4000-8000-000000000001';
    expect(registrationPayload(form, '4006381333931', 'branch-1', key)).toMatchObject({
      name: 'Milk', tax_rate: 'tax-1', client_key: key, opening_quantity: '0',
    });
  });
});
