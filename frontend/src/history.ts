import type { HistoryPoint } from './types';

export type RangeKey = '1M' | '3M' | '1Y' | 'ALL';

const RANGE_DAYS: Record<Exclude<RangeKey, 'ALL'>, number> = {
  '1M': 31,
  '3M': 93,
  '1Y': 366,
};

export function filterHistory(points: HistoryPoint[], range: RangeKey): HistoryPoint[] {
  if (range === 'ALL' || points.length === 0) return points;
  const latest = new Date(`${points.at(-1)!.date}T00:00:00Z`).valueOf();
  const cutoff = latest - RANGE_DAYS[range] * 86_400_000;
  return points.filter(
    point => new Date(`${point.date}T00:00:00Z`).valueOf() >= cutoff,
  );
}

export function comparableChange(points: HistoryPoint[]): {
  amount: number;
  percent: number;
} | null {
  const completePoints = points.filter(point => point.complete);
  if (completePoints.length < 2) return null;
  const first = completePoints[0];
  const last = completePoints.at(-1)!;
  if (first.value === 0) return null;
  const amount = last.value - first.value;
  return { amount, percent: amount / Math.abs(first.value) };
}
