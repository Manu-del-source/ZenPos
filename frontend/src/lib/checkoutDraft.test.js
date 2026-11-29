import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { DRAFT_KEY, readDraft, writeDraft } from './checkoutDraft';
let values;
beforeEach(() => {
  values = new Map();
  vi.stubGlobal('sessionStorage', {
    getItem: (key) => values.get(key) || null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  });
});
afterEach(() => vi.unstubAllGlobals());
it('scrubs legacy phone/contact data without losing recovery identifiers', () => {
  values.set(DRAFT_KEY, JSON.stringify({ saleId: 'sale', paymentId: 'payment', phone: '0722000000', customer: { phone: '0722000000' } }));
  expect(readDraft()).toEqual({ saleId: 'sale', paymentId: 'payment' });
  expect(values.get(DRAFT_KEY)).not.toContain('0722000000');
});
it('never writes unexpected or customer fields', () => {
  writeDraft({ saleId: 'sale', startedAt: 123, phone: '0722000000', customer: 'contact' });
  expect(JSON.parse(values.get(DRAFT_KEY))).toEqual({ saleId: 'sale', startedAt: 123 });
});
it('removes invalid drafts', () => {
  values.set(DRAFT_KEY, '{bad json');
  expect(readDraft()).toBeNull();
  expect(values.has(DRAFT_KEY)).toBe(false);
});
