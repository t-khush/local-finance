import { describe, expect, it } from 'vitest';

import {
  availableTransactionMonths,
  monthlySpendingTrend,
  shiftMonth,
  summarizeTransactionMonth,
} from './transactions';
import type { Transaction } from './types';

const transaction = (
  id: string,
  date: string,
  amount: number,
  group: string,
): Transaction => ({
  id,
  account_id: 'demo-account',
  account_name: 'Demo Card',
  date,
  amount,
  payee: 'Example merchant',
  group,
  notes: '',
  pending: false,
  source: 'manual',
});

const transactions = [
  transaction('1', '2026-06-12', -20, 'Dining'),
  transaction('2', '2026-07-02', -40, 'Groceries'),
  transaction('3', '2026-08-01', -25, 'Dining'),
  transaction('4', '2026-08-02', -75, 'Travel'),
  transaction('5', '2026-08-03', 30, 'Income'),
];

describe('transaction summaries', () => {
  it('summarizes spending, money in, and category shares for one month', () => {
    const summary = summarizeTransactionMonth(transactions, '2026-08');

    expect(summary.spent).toBe(100);
    expect(summary.moneyIn).toBe(30);
    expect(summary.transactions).toHaveLength(3);
    expect(summary.categories).toEqual([
      { category: 'Travel', total: 75, share: 0.75 },
      { category: 'Dining', total: 25, share: 0.25 },
    ]);
  });

  it('builds a continuous list of selectable months', () => {
    expect(availableTransactionMonths(transactions, '2026-08', 3)).toEqual([
      '2026-08',
      '2026-07',
      '2026-06',
    ]);
  });

  it('builds a six-month trend including months with no spending', () => {
    expect(monthlySpendingTrend(transactions, '2026-08')).toEqual([
      { month: '2026-03', total: 0 },
      { month: '2026-04', total: 0 },
      { month: '2026-05', total: 0 },
      { month: '2026-06', total: 20 },
      { month: '2026-07', total: 40 },
      { month: '2026-08', total: 100 },
    ]);
  });

  it('shifts cleanly across year boundaries', () => {
    expect(shiftMonth('2026-01', -1)).toBe('2025-12');
    expect(shiftMonth('2026-12', 1)).toBe('2027-01');
  });
});
