export type Account = {
  id: string;
  name: string;
  institution: string;
  account_type: string;
  account_kind: 'asset' | 'liability';
  tax_treatment: string;
  currency: string;
  source: string;
  balance: number;
  net_worth_value: number;
  as_of_date: string | null;
  last_updated_date: string | null;
};

export type HistoryPoint = {
  date: string;
  value: number;
  source: string;
  anchor_date?: string | null;
  anchor_provider?: string | null;
  complete: boolean;
  covered_accounts: number;
  total_accounts: number;
};

export type History = {
  scope: 'overall' | 'account';
  account_id?: string;
  account_name?: string;
  account_count: number;
  points: HistoryPoint[];
};

export type BenchmarkPoint = {
  date: string;
  value: number;
};

export type BenchmarkHistory = {
  symbol: 'SPY';
  provider: 'yahoo';
  price_type: 'adjusted_close';
  points: BenchmarkPoint[];
};

export type BenchmarkComparisonPoint = {
  date: string;
  portfolio_growth: number;
  benchmark_growth: number;
};

export type Dashboard = {
  net_worth: number;
  assets: number;
  liabilities: number;
  investments: number;
  accounts: Account[];
  history: History;
};

export type Holding = {
  account_id: string;
  account_name: string;
  symbol: string;
  name: string;
  quantity: number;
  statement_price: number | null;
  current_price: number | null;
  statement_value: number;
  current_value: number;
  cost_basis: number | null;
  asset_type: string;
  statement_date: string;
  quote_date: string | null;
};

export type ImportRecord = {
  id: string;
  account_id: string;
  account_name: string;
  provider: string;
  statement_date: string;
  source_file_name: string;
  total_value: number;
  period_start_date: string | null;
  activity_count: number;
  reconciliation: ImportReconciliation | null;
  history_status: 'pending' | 'ready' | 'partial';
  imported_at: string;
};

export type ImportReconciliation = {
  status: 'initial_anchor' | 'reconciled' | 'reconciled_with_adjustments' | 'anchor_only';
  statement_authoritative: boolean;
  previous_statement_date: string | null;
  activity_count: number;
  difference_count: number;
  quantity_differences: Array<{
    symbol: string;
    calculated_quantity: number;
    statement_quantity: number;
    adjustment: number;
  }>;
  cash_difference: number;
  message: string;
};

export type HistoryBackfill = {
  status: 'ready' | 'partial' | 'no_statements' | 'not_investment_account';
  point_count: number;
  finalized_count?: number;
  provisional_count?: number;
  projected_count?: number;
  historical_price_count?: number;
  errors: Array<{ symbol: string; reason: string }>;
};

export type StatementImportResult = {
  id: string;
  account_id: string;
  provider: string;
  statement_date: string;
  source_account_name?: string | null;
  position_count: number;
  total_value: number;
  activity_count: number;
  reconciliation: ImportReconciliation;
  history_backfill: HistoryBackfill;
};

export type Transaction = {
  id: string;
  account_id: string;
  account_name: string;
  date: string;
  amount: number;
  payee: string;
  group: string;
  notes: string;
  pending: boolean;
  source: string;
};

export type SimpleFinStatus = {
  provider: 'SimpleFIN';
  configured: boolean;
  linked_accounts: number;
  message: string;
};

export type SimpleFinAccount = {
  external_id: string;
  name: string;
  institution: string;
  organization_domain: string;
  currency: string;
  balance: number;
  balance_date: string;
  linked?: boolean;
};

export type ProjectionPoint = {
  age: number;
  balance: number;
  annual_spending: number;
  retirement_income: number;
  target_nest_egg: number;
};

export type Projection = {
  points: ProjectionPoint[];
  fi_age: number | null;
  depleted_age: number | null;
  retirement_balance: number;
  ending_balance: number;
  target_at_retirement: number;
};
