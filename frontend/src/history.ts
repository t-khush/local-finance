import type { BenchmarkComparisonPoint, BenchmarkPoint, HistoryPoint } from './types';

export type RangeKey = '1M' | '3M' | '1Y' | 'ALL';

const RANGE_DAYS: Record<Exclude<RangeKey, 'ALL'>, number> = {
  '1M': 31,
  '3M': 93,
  '1Y': 366,
};

export function calendarDateTimestamp(value: string): number {
  const [year, month, day] = value.split('-').map(Number);
  return new Date(year, month - 1, day).valueOf();
}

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

export function compareHistoryToBenchmark(
  portfolio: HistoryPoint[],
  benchmark: BenchmarkPoint[],
): BenchmarkComparisonPoint[] {
  if (portfolio.length < 2 || benchmark.length < 2) return [];
  const sortedBenchmark = [...benchmark].sort((left, right) => left.date.localeCompare(right.date));
  const aligned: Array<{ date: string; portfolio: number; benchmark: number }> = [];
  let benchmarkIndex = -1;
  for (const point of portfolio) {
    while (
      benchmarkIndex + 1 < sortedBenchmark.length
      && sortedBenchmark[benchmarkIndex + 1].date <= point.date
    ) {
      benchmarkIndex += 1;
    }
    if (benchmarkIndex >= 0 && point.value !== 0) {
      aligned.push({
        date: point.date,
        portfolio: point.value,
        benchmark: sortedBenchmark[benchmarkIndex].value,
      });
    }
  }
  if (aligned.length < 2) return [];
  const portfolioStart = aligned[0].portfolio;
  const benchmarkStart = aligned[0].benchmark;
  if (!portfolioStart || !benchmarkStart) return [];
  return aligned.map(point => ({
    date: point.date,
    portfolio_growth: point.portfolio / portfolioStart - 1,
    benchmark_growth: point.benchmark / benchmarkStart - 1,
  }));
}
