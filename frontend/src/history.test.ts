import { describe, expect, it } from 'vitest';

import { comparableChange, filterHistory } from './history';
import type { HistoryPoint } from './types';

const point = (date: string, value: number, complete = true): HistoryPoint => ({
  date,
  value,
  complete,
  source: 'statement',
  covered_accounts: complete ? 2 : 1,
  total_accounts: 2,
});

describe('wealth history', () => {
  it('does not report growth across incomplete account coverage', () => {
    expect(
      comparableChange([
        point('2026-06-30', 35_302.68, false),
        point('2026-08-03', 661_318.48),
      ]),
    ).toBeNull();
  });

  it('reports a comparable complete change', () => {
    expect(
      comparableChange([
        point('2026-06-30', 500_000),
        point('2026-08-03', 550_000),
      ]),
    ).toEqual({ amount: 50_000, percent: 0.1 });
  });

  it('starts after an incomplete aggregate point when complete history follows', () => {
    const change = comparableChange([
      point('2026-06-30', 35_302.68, false),
      point('2026-08-03', 661_237.2),
      point('2026-08-04', 661_326.8),
    ]);
    expect(change?.amount).toBeCloseTo(89.6);
    expect(change?.percent).toBeCloseTo(89.6 / 661_237.2);
  });

  it('filters history relative to its latest point', () => {
    expect(
      filterHistory(
        [point('2025-01-01', 1), point('2026-07-15', 2), point('2026-08-03', 3)],
        '1M',
      ).map(item => item.date),
    ).toEqual(['2026-07-15', '2026-08-03']);
  });
});
