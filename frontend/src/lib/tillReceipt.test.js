import { expect, it } from 'vitest';
import { tillText } from './tillReceipt';

it('shows the signed variance, shortage and separate mobile payments without signatures', () => {
  const text = tillText({
    organization: 'Store', branch: 'Main', till: '01', cashier: 'Ian', reference: 'T-123',
    currency: 'KES', opened: '2026-12-27T08:00', closed: '2026-12-27T20:30',
    transactions: 1, quantities: [['units', '1']], gross: '31700', discounts: 0, tax: 0,
    returns: 0, net: 31700, cash: 30000, card: 0, mpesa: 1700, manual_mpesa: 0, api_mpesa: 1700,
    received: 31700, opening: 5000, drawer_in: 30000, drawer_refunds: 0, manual_in: 0,
    manual_out: 0, drops: 0, expected: 30000, actual: 29800, variance: -200, shortage: 200,
    excess: 0, status: 'SHORT', voids: 0, void_total: 0, refunds: 0, unsettled: 0,
    held_here: 0, mpesa_exceptions: [], closed_by: 'Ian',
  });
  expect(text).toMatch(/Variance\s+-200\.00/);
  expect(text).toMatch(/SHORTAGE\s+200\.00/);
  expect(text).toMatch(/M-Pesa\s+1,700\.00/);
  expect(text).not.toMatch(/signature|NaN|float|5,000\.00/i);
});
