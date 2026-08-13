import { describe, expect, it } from 'vitest';

import {
  calendarDateTimestamp,
  compareHistoryToBenchmark,
  comparableChange,
  filterHistory,
} from './history';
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
  it('keeps date-only history points on their local calendar date', () => {
    const rendered = new Date(calendarDateTimestamp('2026-06-30'));
    expect([
      rendered.getFullYear(),
      rendered.getMonth() + 1,
      rendered.getDate(),
    ]).toEqual([2026, 6, 30]);
    expect(rendered.getHours()).toBe(0);
  });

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

  it('normalizes portfolio and SPY growth from their first comparable date', () => {
    const comparison = compareHistoryToBenchmark(
      [
        point('2026-08-02', 90),
        point('2026-08-03', 100),
        point('2026-08-04', 110),
      ],
      [
        { date: '2026-08-03', value: 500 },
        { date: '2026-08-04', value: 525 },
      ],
    );
    expect(comparison.map(item => item.date)).toEqual(['2026-08-03', '2026-08-04']);
    expect(comparison[0].portfolio_growth).toBe(0);
    expect(comparison[0].benchmark_growth).toBe(0);
    expect(comparison[1].portfolio_growth).toBeCloseTo(0.1);
    expect(comparison[1].benchmark_growth).toBeCloseTo(0.05);
  });

  it('carries the latest SPY close across a missing market date', () => {
    const comparison = compareHistoryToBenchmark(
      [point('2026-08-03', 100), point('2026-08-04', 102), point('2026-08-05', 103)],
      [{ date: '2026-08-03', value: 500 }, { date: '2026-08-05', value: 510 }],
    );
    expect(comparison[1].date).toBe('2026-08-04');
    expect(comparison[1].portfolio_growth).toBeCloseTo(0.02);
    expect(comparison[1].benchmark_growth).toBe(0);
  });
});
