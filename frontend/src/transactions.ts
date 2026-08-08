import type { Transaction } from './types';

export type CategorySpend = {
  category: string;
  total: number;
  share: number;
};

export type MonthlySpend = {
  month: string;
  total: number;
};

export type TransactionMonthSummary = {
  month: string;
  transactions: Transaction[];
  spent: number;
  moneyIn: number;
  categories: CategorySpend[];
};

export function currentMonthKey(now = new Date()): string {
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
}

export function shiftMonth(month: string, offset: number): string {
  const [year, monthNumber] = month.split('-').map(Number);
  const shifted = new Date(Date.UTC(year, monthNumber - 1 + offset, 1));
  return `${shifted.getUTCFullYear()}-${String(shifted.getUTCMonth() + 1).padStart(2, '0')}`;
}

export function monthLabel(month: string, style: 'long' | 'short' = 'long'): string {
  return new Intl.DateTimeFormat('en-US', {
    month: style,
    year: style === 'long' ? 'numeric' : undefined,
    timeZone: 'UTC',
  }).format(new Date(`${month}-01T00:00:00Z`));
}

export function availableTransactionMonths(
  transactions: Transaction[],
  currentMonth: string,
  minimumMonths = 12,
): string[] {
  const transactionMonths = transactions.map(item => item.date.slice(0, 7));
  const lookbackMonth = shiftMonth(currentMonth, -(Math.max(1, minimumMonths) - 1));
  const firstMonth = [...transactionMonths, lookbackMonth].sort()[0];
  const lastMonth = [...transactionMonths, currentMonth].sort().at(-1) ?? currentMonth;
  const months: string[] = [];
  let cursor = firstMonth;
  while (cursor <= lastMonth && months.length < 600) {
    months.push(cursor);
    cursor = shiftMonth(cursor, 1);
  }
  return months.reverse();
}

export function summarizeTransactionMonth(
  transactions: Transaction[],
  month: string,
): TransactionMonthSummary {
  const visible = transactions.filter(item => item.date.startsWith(month));
  const categoryTotals = new Map<string, number>();
  let spent = 0;
  let moneyIn = 0;

  for (const item of visible) {
    if (item.amount < 0) {
      const amount = Math.abs(item.amount);
      spent += amount;
      categoryTotals.set(item.group, (categoryTotals.get(item.group) ?? 0) + amount);
    } else {
      moneyIn += item.amount;
    }
  }

  const categories = [...categoryTotals.entries()]
    .sort((left, right) => right[1] - left[1])
    .map(([category, total]) => ({
      category,
      total,
      share: spent > 0 ? total / spent : 0,
    }));

  return { month, transactions: visible, spent, moneyIn, categories };
}

export function monthlySpendingTrend(
  transactions: Transaction[],
  endMonth: string,
  count = 6,
): MonthlySpend[] {
  return Array.from({ length: count }, (_, index) => {
    const month = shiftMonth(endMonth, index - count + 1);
    return {
      month,
      total: transactions
        .filter(item => item.amount < 0 && item.date.startsWith(month))
        .reduce((sum, item) => sum + Math.abs(item.amount), 0),
    };
  });
}
