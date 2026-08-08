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
};

export type HistoryPoint = {
  date: string;
  value: number;
  source: string;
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
  imported_at: string;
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
