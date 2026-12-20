import { afterEach, describe, expect, it, vi } from 'vitest';
import { basketSnapshot, heldKey, readHeld, resolveHeld, writeHeld } from './heldSales';

const cashier = { id: 'staff', organization: 'org' };
const key = heldKey(cashier, 'branch', 'retail', 'till', 'shift');
const basket = basketSnapshot([{
  id: 'rice', name: 'Rice', registerBarcode: '003', quantity: 0.375,
  price: 190, customer: 'private', phone: 'private', payment: 'private',
}]);

afterEach(() => vi.unstubAllGlobals());

describe('held sales', () => {
  it('isolates each cashier, organization, branch, department, till and shift', () => {
    const keys = [
      key,
      heldKey({ ...cashier, id: 'other' }, 'branch', 'retail', 'till', 'shift'),
      heldKey({ ...cashier, organization: 'other' }, 'branch', 'retail', 'till', 'shift'),
      heldKey(cashier, 'other', 'retail', 'till', 'shift'),
      heldKey(cashier, 'branch', 'other', 'till', 'shift'),
      heldKey(cashier, 'branch', 'retail', 'other', 'shift'),
      heldKey(cashier, 'branch', 'retail', 'till', 'other'),
    ];
    expect(new Set(keys).size).toBe(keys.length);
    expect(heldKey(null, 'branch')).toBeNull();
    expect(heldKey(cashier, '')).toBeNull();
  });

  it('keeps only the label, product and combined weight, then uses the current price', async () => {
    expect(basket.lines).toEqual([{ id: 'rice', name: 'Rice', barcode: '003', quantity: 0.375 }]);
    const data = { id: 'rice', price: 200, unit_allows_fraction: true, stock_level: '0.375',
      track_inventory: true, scan_quantity: '0.125' };
    const api = { get: vi.fn().mockResolvedValue({ data }) };
    const items = await resolveHeld(basket, 'branch', api);
    expect(items[0]).toMatchObject({ quantity: 0.375, price: 200, registerBarcode: '003' });
    expect(api.get).toHaveBeenCalledWith('/products/search/', expect.objectContaining({
      params: { barcode: '003', branch: 'branch' },
    }));
    api.get.mockResolvedValue({ data: { ...data, id: 'other' } });
    await expect(resolveHeld(basket, 'branch', api)).rejects.toThrow('Check the label');
  });

  it('rejects corrupt or duplicate lines instead of replacing an existing cart', () => {
    const invalid = { ...basket, lines: [...basket.lines, ...basket.lines] };
    vi.stubGlobal('sessionStorage', { getItem: () => JSON.stringify([invalid]), setItem: vi.fn() });
    expect(readHeld(key)).toBeNull();
    expect(writeHeld(key, [invalid])).toBe(false);
    expect(sessionStorage.setItem).not.toHaveBeenCalled();
  });
});
