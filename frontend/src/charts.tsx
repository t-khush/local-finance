import {
  ArcElement,
  BarElement,
  CategoryScale,
  Chart as ChartJS,
  Filler,
  Legend,
  LineElement,
  LinearScale,
  PointElement,
  TimeScale,
  Tooltip,
  type ChartOptions,
  type ScriptableLineSegmentContext,
} from 'chart.js';
import 'chartjs-adapter-date-fns';
import { Bar, Doughnut, Line } from 'react-chartjs-2';

import type { CategorySpend, MonthlySpend } from './transactions';
import { calendarDateTimestamp } from './history';
import type { BenchmarkComparisonPoint, HistoryPoint, ProjectionPoint } from './types';

ChartJS.register(
  CategoryScale,
  ArcElement,
  BarElement,
  LinearScale,
  TimeScale,
  PointElement,
  LineElement,
  Filler,
  Tooltip,
  Legend,
);

const categoryColors = [
  '#6d4aff',
  '#2f9574',
  '#ef8d61',
  '#4f91b8',
  '#d5a33f',
  '#a863b4',
  '#aaa2b0',
];

const money = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  maximumFractionDigits: 0,
});

export function WealthHistoryChart({ points }: { points: HistoryPoint[] }) {
  const values = points.map(point => ({
    x: calendarDateTimestamp(point.date),
    y: point.value,
  }));
  const options: ChartOptions<'line'> = {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    normalized: true,
    interaction: { mode: 'index', axis: 'x', intersect: false },
    plugins: {
      legend: { display: false },
      tooltip: {
        displayColors: false,
        callbacks: {
          label: context => money.format(Number(context.parsed.y)),
          afterLabel: context => {
            const point = points[context.dataIndex];
            const anchorDate = point.anchor_date
              ? new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
                .format(calendarDateTimestamp(point.anchor_date))
              : null;
            const source = point.source === 'provisional'
              ? 'Estimate using the latest statement holdings and Yahoo closing prices'
              : point.source === 'projected'
                ? `Estimated from ${anchorDate ?? 'the latest'} holdings snapshot`
              : point.source === 'reconstructed'
                ? 'Calculated from confirmed statement activity and Yahoo closing prices'
                : point.source === 'estimated'
                  ? 'Estimate; imported activity did not fully explain the next statement'
                  : point.source;
            return point.complete
              ? `${source} · complete account coverage`
              : `${point.covered_accounts} of ${point.total_accounts} accounts included`;
          },
        },
      },
      decimation: { enabled: true, algorithm: 'min-max' },
    },
    scales: {
      x: {
        type: 'time',
        time: { unit: 'day', displayFormats: { day: 'MMM d' } },
        grid: { display: false },
        border: { display: false },
        ticks: {
          source: 'auto',
          autoSkip: true,
          maxTicksLimit: 8,
          maxRotation: 0,
          color: '#857f8b',
        },
      },
      y: {
        grid: { color: '#ece8e3' },
        border: { display: false },
        ticks: { color: '#857f8b', callback: value => money.format(Number(value)) },
      },
    },
  };
  return (
    <div className="chart-shell">
      <Line
        aria-label="Net worth history"
        role="img"
        data={{
          datasets: [
            {
              label: 'Value',
              data: values,
              parsing: false,
              borderColor: '#6d4aff',
              backgroundColor: 'rgba(109, 74, 255, .10)',
              borderWidth: 3,
              fill: true,
              pointRadius: points.length < 16 ? 4 : 0,
              pointHoverRadius: 6,
              pointBackgroundColor: context =>
                ['provisional', 'projected', 'estimated'].includes(points[context.dataIndex]?.source)
                  ? '#afa8ba'
                  : points[context.dataIndex]?.complete ? '#6d4aff' : '#afa8ba',
              segment: {
                borderDash: (context: ScriptableLineSegmentContext) =>
                  points[context.p0DataIndex]?.complete &&
                  points[context.p1DataIndex]?.complete &&
                  !['provisional', 'projected', 'estimated'].includes(points[context.p0DataIndex]?.source) &&
                  !['provisional', 'projected', 'estimated'].includes(points[context.p1DataIndex]?.source)
                    ? undefined
                    : [7, 7],
              },
            },
          ],
        }}
        options={options}
      />
    </div>
  );
}

export function BenchmarkComparisonChart({ points }: { points: BenchmarkComparisonPoint[] }) {
  const options: ChartOptions<'line'> = {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    normalized: true,
    interaction: { mode: 'index', axis: 'x', intersect: false },
    plugins: {
      legend: {
        display: true,
        position: 'bottom',
        labels: { usePointStyle: true, pointStyle: 'line', color: '#6f6873' },
      },
      tooltip: {
        callbacks: {
          label: context => `${context.dataset.label}: ${new Intl.NumberFormat('en-US', {
            style: 'percent',
            maximumFractionDigits: 2,
            signDisplay: 'exceptZero',
          }).format(Number(context.parsed.y))}`,
        },
      },
      decimation: { enabled: true, algorithm: 'min-max' },
    },
    scales: {
      x: {
        type: 'time',
        time: { unit: 'day', displayFormats: { day: 'MMM d' } },
        grid: { display: false },
        border: { display: false },
        ticks: { source: 'auto', autoSkip: true, maxTicksLimit: 8, maxRotation: 0, color: '#857f8b' },
      },
      y: {
        grid: { color: '#ece8e3' },
        border: { display: false },
        ticks: {
          color: '#857f8b',
          callback: value => new Intl.NumberFormat('en-US', {
            style: 'percent',
            maximumFractionDigits: 0,
            signDisplay: 'exceptZero',
          }).format(Number(value)),
        },
      },
    },
  };
  return (
    <div className="chart-shell benchmark-chart">
      <Line
        aria-label="Investment growth compared with SPY"
        role="img"
        data={{
          datasets: [
            {
              label: 'Your investments',
              data: points.map(point => ({
                x: calendarDateTimestamp(point.date),
                y: point.portfolio_growth,
              })),
              parsing: false,
              borderColor: '#6d4aff',
              backgroundColor: 'rgba(109, 74, 255, .08)',
              borderWidth: 3,
              pointRadius: 0,
              pointHoverRadius: 5,
            },
            {
              label: 'SPY',
              data: points.map(point => ({
                x: calendarDateTimestamp(point.date),
                y: point.benchmark_growth,
              })),
              parsing: false,
              borderColor: '#2f9574',
              borderWidth: 2.5,
              borderDash: [7, 6],
              pointRadius: 0,
              pointHoverRadius: 5,
            },
          ],
        }}
        options={options}
      />
    </div>
  );
}

export function ProjectionChart({ points }: { points: ProjectionPoint[] }) {
  return (
    <div className="chart-shell projection-chart">
      <Line
        aria-label="Retirement balance projection"
        role="img"
        data={{
          labels: points.map(point => point.age),
          datasets: [
            {
              label: 'Projected portfolio',
              data: points.map(point => point.balance),
              borderColor: '#6d4aff',
              backgroundColor: 'rgba(109, 74, 255, .08)',
              borderWidth: 3,
              fill: true,
              pointRadius: 0,
            },
            {
              label: 'Target portfolio',
              data: points.map(point => point.target_nest_egg),
              borderColor: '#ef8d61',
              borderDash: [7, 6],
              borderWidth: 2,
              pointRadius: 0,
            },
          ],
        }}
        options={{
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: { position: 'bottom', labels: { usePointStyle: true } },
            tooltip: {
              callbacks: {
                label: context =>
                  `${context.dataset.label}: ${money.format(context.parsed.y ?? 0)}`,
              },
            },
          },
          scales: {
            x: { grid: { display: false }, title: { display: true, text: 'Age' } },
            y: { grid: { color: '#ece8e3' }, ticks: { callback: value => money.format(Number(value)) } },
          },
        }}
      />
    </div>
  );
}

export function MonthlySpendingChart({
  points,
  selectedMonth,
}: {
  points: MonthlySpend[];
  selectedMonth: string;
}) {
  return (
    <div className="transaction-chart-shell">
      <Bar
        aria-label="Monthly spending trend"
        role="img"
        data={{
          labels: points.map(point => monthLabel(point.month)),
          datasets: [
            {
              label: 'Spent',
              data: points.map(point => point.total),
              backgroundColor: points.map(point =>
                point.month === selectedMonth ? '#6d4aff' : '#d9d0ff',
              ),
              borderRadius: 7,
              borderSkipped: false,
            },
          ],
        }}
        options={{
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          plugins: {
            legend: { display: false },
            tooltip: {
              displayColors: false,
              callbacks: {
                label: context => money.format(Number(context.parsed.y)),
              },
            },
          },
          scales: {
            x: {
              grid: { display: false },
              border: { display: false },
              ticks: { color: '#857f8b' },
            },
            y: {
              beginAtZero: true,
              grid: { color: '#ece8e3' },
              border: { display: false },
              ticks: {
                color: '#857f8b',
                callback: value => money.format(Number(value)),
              },
            },
          },
        }}
      />
    </div>
  );
}

export function CategoryBreakdownChart({ items }: { items: CategorySpend[] }) {
  const chartItems = items.slice(0, 6);
  const remaining = items.slice(6).reduce((sum, item) => sum + item.total, 0);
  if (remaining > 0) {
    chartItems.push({ category: 'Other categories', total: remaining, share: 0 });
  }
  return (
    <div className="category-chart-shell">
      <Doughnut
        aria-label="Spending by category"
        role="img"
        data={{
          labels: chartItems.map(item => item.category),
          datasets: [
            {
              data: chartItems.map(item => item.total),
              backgroundColor: categoryColors,
              borderColor: '#fff',
              borderWidth: 3,
              hoverOffset: 4,
            },
          ],
        }}
        options={{
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          cutout: '68%',
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                label: context => `${context.label}: ${money.format(Number(context.parsed))}`,
              },
            },
          },
        }}
      />
    </div>
  );
}

function monthLabel(month: string): string {
  return new Intl.DateTimeFormat('en-US', { month: 'short', timeZone: 'UTC' }).format(
    new Date(`${month}-01T00:00:00Z`),
  );
}
