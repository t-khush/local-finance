import {
  ArrowLeft,
  ArrowDownRight,
  ArrowUpRight,
  BarChart3,
  Building2,
  ChevronLeft,
  ChevronRight,
  CircleDollarSign,
  CloudCog,
  FileUp,
  Landmark,
  LayoutDashboard,
  LineChart,
  Link2,
  Menu,
  Pencil,
  Plus,
  RefreshCw,
  ReceiptText,
  ShieldCheck,
  Sparkles,
  Target,
  Trash2,
  WalletCards,
  X,
} from 'lucide-react';
import { type DragEvent, FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { api } from './api';
import { accountFreshness } from './accountFreshness';
import {
  CategoryBreakdownChart,
  MonthlySpendingChart,
  ProjectionChart,
  BenchmarkComparisonChart,
  WealthHistoryChart,
} from './charts';
import {
  compareHistoryToBenchmark,
  comparableChange,
  filterHistory,
  type RangeKey,
} from './history';
import { accountsRoute, type AppRoute, overviewRoute, parseRoute, routeUrl, type View } from './routes';
import {
  availableTransactionMonths,
  currentMonthKey,
  monthLabel,
  monthlySpendingTrend,
  shiftMonth,
  summarizeTransactionMonth,
} from './transactions';
import type {
  Account,
  BenchmarkHistory,
  Dashboard,
  History,
  Holding,
  ImportReconciliation,
  StatementImportResult,
  ImportRecord,
  Projection,
  SimpleFinAccount,
  SimpleFinStatus,
  Transaction,
} from './types';

const money = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  maximumFractionDigits: 2,
});
const compactMoney = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  notation: 'compact',
  maximumFractionDigits: 1,
});
const percent = new Intl.NumberFormat('en-US', {
  style: 'percent',
  maximumFractionDigits: 2,
  signDisplay: 'exceptZero',
});
const sharePercent = new Intl.NumberFormat('en-US', {
  style: 'percent',
  maximumFractionDigits: 1,
});
const statementDate = (value: string) => new Intl.DateTimeFormat('en-US', {
  month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC',
}).format(new Date(`${value}T00:00:00Z`));
const explainReconciliation = (result: ImportReconciliation | null, provider?: string) => {
  if (!result) return 'Statement saved as an exact account value.';
  if (provider === 'fidelity' || provider === 'schwab') {
    return result.previous_statement_date
      ? 'Saved as a new exact CSV holdings anchor. Changes since the prior CSV are not assigned to specific trade dates.'
      : 'Saved as the first exact CSV holdings anchor for this account.';
  }
  if (result.status === 'initial_anchor') {
    return 'Saved as the first exact statement value for this account.';
  }
  if (result.difference_count) {
    return `The imported activity did not fully explain the new statement. Local Finance used the statement's reported holdings and cash and adjusted ${result.difference_count} difference${result.difference_count === 1 ? '' : 's'}.`;
  }
  return `Matched ${result.activity_count} statement entries to the reported holdings and cash. No differences found.`;
};

const investmentTypes = new Set([
  'taxable_brokerage',
  'roth_ira',
  'traditional_ira',
  '401k',
]);

function MetricCard({
  label,
  value,
  tone = 'lavender',
  detail,
}: {
  label: string;
  value: number;
  tone?: 'lavender' | 'mint' | 'peach' | 'sky';
  detail: string;
}) {
  return (
    <article className={`metric-card ${tone}`}>
      <span>{label}</span>
      <strong>{money.format(value)}</strong>
      <small>{detail}</small>
    </article>
  );
}

function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="empty-state">
      <div className="empty-icon"><Sparkles size={21} /></div>
      <h3>{title}</h3>
      <p>{description}</p>
      {action}
    </div>
  );
}

function StatementFileDrop({
  provider,
  file,
  onFile,
  onRejected,
  modal = false,
}: {
  provider: string;
  file: File | null;
  onFile: (file: File) => void;
  onRejected: (message: string) => void;
  modal?: boolean;
}) {
  const [dragging, setDragging] = useState(false);
  const pdf = provider === 'robinhood';
  const format = pdf ? 'PDF' : 'CSV';
  const accept = pdf
    ? 'application/pdf,.pdf'
    : '.csv,.txt,text/csv,text/plain,text/tab-separated-values';
  const useFile = (candidate: File | null) => {
    if (!candidate) return;
    const name = candidate.name.toLowerCase();
    const valid = pdf ? name.endsWith('.pdf') : name.endsWith('.csv') || name.endsWith('.txt');
    if (!valid) {
      onRejected(pdf ? 'Choose a PDF file for Robinhood.' : 'Choose a CSV or text export for this brokerage.');
      return;
    }
    onFile(candidate);
  };
  const drop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    setDragging(false);
    useFile(event.dataTransfer.files.item(0));
  };

  return (
    <label
      className={`file-field statement-drop${dragging ? ' dragging' : ''}${modal ? ' modal-file' : ''}`}
      onDragEnter={event => { event.preventDefault(); setDragging(true); }}
      onDragOver={event => { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; setDragging(true); }}
      onDragLeave={() => setDragging(false)}
      onDrop={drop}
    >
      <input
        key={`${provider}-${file?.name ?? 'empty'}`}
        type="file"
        accept={accept}
        aria-label={`${format} statement file`}
        onChange={event => useFile(event.target.files?.item(0) ?? null)}
      />
      <span>
        <FileUp size={20} />
        <span className="file-drop-copy">
          <strong>{file?.name ?? `Choose ${format}${modal ? ' statement' : ''}`}</strong>
          <small>{file ? 'Ready to import' : `or drag and drop ${format}`}</small>
        </span>
      </span>
    </label>
  );
}

function StatementDateField({
  provider,
  value,
  onChange,
}: {
  provider: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label>
      Statement date
      {provider === 'robinhood'
        ? <span className="detected-date">Detected from PDF</span>
        : <input type="date" value={value} onChange={event => onChange(event.target.value)} />}
      <small>{provider === 'robinhood' ? 'The PDF statement period supplies the exact date' : 'Used if the export does not contain a date'}</small>
    </label>
  );
}

function App() {
  const [initialRoute] = useState<AppRoute>(() => parseRoute(window.location.pathname, window.location.search));
  const [view, setView] = useState<View>(initialRoute.view);
  const [menuOpen, setMenuOpen] = useState(false);
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [history, setHistory] = useState<History | null>(null);
  const [holdings, setHoldings] = useState<Holding[]>([]);
  const [imports, setImports] = useState<ImportRecord[]>([]);
  const [transactions, setTransactions] = useState<Transaction[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [showAccountForm, setShowAccountForm] = useState(false);
  const [showTransactionForm, setShowTransactionForm] = useState(false);
  const [selectedAccountId, setSelectedAccountId] = useState<string | null>(initialRoute.accountId);
  const [investmentFilter, setInvestmentFilter] = useState(initialRoute.investmentFilter);
  const [statementImportOpen, setStatementImportOpen] = useState(initialRoute.statementImportOpen);

  const applyRoute = useCallback((route: AppRoute) => {
    setView(route.view);
    setSelectedAccountId(route.accountId);
    setInvestmentFilter(route.investmentFilter);
    setStatementImportOpen(route.statementImportOpen);
    setShowAccountForm(false);
    setShowTransactionForm(false);
    setMenuOpen(false);
    window.scrollTo({ top: 0, left: 0 });
  }, []);

  const commitRoute = useCallback((route: AppRoute, replace = false) => {
    const url = routeUrl(route);
    const currentUrl = `${window.location.pathname}${window.location.search}`;
    if (url !== currentUrl) {
      const state = replace
        ? { ...(window.history.state ?? {}), localFinance: true }
        : { localFinance: true, from: currentUrl };
      window.history[replace ? 'replaceState' : 'pushState'](state, '', url);
    }
    applyRoute(route);
  }, [applyRoute]);

  const load = useCallback(async () => {
    try {
      setError(null);
      const [nextDashboard, nextHoldings, nextImports, nextTransactions] =
        await Promise.all([
          api.get<Dashboard>('/api/dashboard'),
          api.get<Holding[]>('/api/holdings'),
          api.get<ImportRecord[]>('/api/imports'),
          api.get<Transaction[]>('/api/transactions'),
        ]);
      setDashboard(nextDashboard);
      setHistory(nextDashboard.history);
      setHoldings(nextHoldings);
      setImports(nextImports);
      setTransactions(nextTransactions);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : String(loadError));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const canonicalUrl = routeUrl(initialRoute);
    window.history.replaceState(
      { ...(window.history.state ?? {}), localFinance: true },
      '',
      canonicalUrl,
    );
    const handlePopState = () => {
      applyRoute(parseRoute(window.location.pathname, window.location.search));
    };
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [applyRoute, initialRoute]);

  const navigate = (nextView: View) => {
    commitRoute({ ...overviewRoute(), view: nextView });
  };

  const openAccountDetail = (accountId: string) => {
    commitRoute({ ...accountsRoute(), accountId });
  };

  const closeAccountDetail = () => {
    const state = window.history.state as { localFinance?: boolean; from?: string } | null;
    if (state?.localFinance && state.from === '/accounts') {
      window.history.back();
    } else {
      commitRoute(accountsRoute(), true);
    }
  };

  const openAccountPortfolio = (accountId: string, addStatement = false) => {
    commitRoute({
      view: 'investments',
      accountId: null,
      investmentFilter: accountId,
      statementImportOpen: addStatement,
    });
  };

  const flash = (message: string) => {
    setNotice(message);
    window.setTimeout(() => setNotice(null), 5000);
  };

  const refreshPrices = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api.post<{
        updated_count: number;
        errors: unknown[];
        skipped_symbols: string[];
      }>(
        '/api/prices/refresh',
      );
      await load();
      flash(
        `Updated ${result.updated_count} ticker${result.updated_count === 1 ? '' : 's'}${result.skipped_symbols.length ? `; ${result.skipped_symbols.length} plan holding CUSIPs kept at statement value` : ''}${result.errors.length ? `; ${result.errors.length} could not be priced` : ''}.`,
      );
    } catch (refreshError) {
      setError(refreshError instanceof Error ? refreshError.message : String(refreshError));
    } finally {
      setBusy(false);
    }
  };

  const investmentAccounts = dashboard?.accounts.filter(account =>
    investmentTypes.has(account.account_type),
  ) ?? [];
  const selectedAccount = dashboard?.accounts.find(account => account.id === selectedAccountId) ?? null;

  return (
    <div className="app-shell">
      <aside className={`sidebar ${menuOpen ? 'open' : ''}`}>
        <div className="brand">
          <div className="brand-mark"><LineChart size={23} /></div>
          <div><strong>Local Finance</strong><span>Private wealth workspace</span></div>
          <button className="mobile-close" onClick={() => setMenuOpen(false)} aria-label="Close menu"><X /></button>
        </div>
        <nav>
          <NavItem active={view === 'overview'} icon={<LayoutDashboard />} label="Overview" onClick={() => navigate('overview')} />
          <NavItem active={view === 'accounts'} icon={<Building2 />} label="Accounts" onClick={() => navigate('accounts')} />
          <NavItem active={view === 'investments'} icon={<BarChart3 />} label="Investments" onClick={() => navigate('investments')} />
          <NavItem active={view === 'planning'} icon={<Target />} label="Planning" onClick={() => navigate('planning')} />
          <NavItem active={view === 'transactions'} icon={<WalletCards />} label="Transactions" onClick={() => navigate('transactions')} />
          <NavItem active={view === 'connections'} icon={<Link2 />} label="Connections" onClick={() => navigate('connections')} />
        </nav>
        <div className="privacy-note"><ShieldCheck size={18} /><span>Your statements and database stay on this machine.</span></div>
      </aside>
      <main>
        <header className="topbar">
          <button className="menu-button" onClick={() => setMenuOpen(true)} aria-label="Open menu"><Menu /></button>
          <div>
            <p className="eyebrow">{new Date().toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' })}</p>
            <h1>{selectedAccount?.name ?? (view === 'overview' ? 'Your financial picture' : view[0].toUpperCase() + view.slice(1))}</h1>
          </div>
          <div className="topbar-actions">
            <button className="button secondary" onClick={refreshPrices} disabled={busy || holdings.length === 0}><RefreshCw size={17} className={busy ? 'spin' : ''} /> Refresh prices</button>
            {view === 'transactions'
              ? <button className="button primary" onClick={() => setShowTransactionForm(true)}><Plus size={18} /> Add transaction</button>
              : <button className="button primary" onClick={() => setShowAccountForm(true)}><Plus size={18} /> Add account</button>}
          </div>
        </header>

        {notice && <div className="notice success">{notice}</div>}
        {error && <div className="notice error"><span>{error}</span><button onClick={() => setError(null)} aria-label="Dismiss error"><X size={17} /></button></div>}

        {loading ? (
          <div className="loading"><RefreshCw className="spin" /> Building your financial picture…</div>
        ) : (
          <>
            {view === 'accounts' && dashboard && selectedAccount && (
              <AccountDetail
                account={selectedAccount}
                holdings={holdings.filter(item => item.account_id === selectedAccount.id)}
                imports={imports.filter(item => item.account_id === selectedAccount.id)}
                onBack={closeAccountDetail}
                onViewPortfolio={openAccountPortfolio}
                onUpdated={load}
                onDeleted={async () => { commitRoute(accountsRoute(), true); await load(); flash(`${selectedAccount.name} deleted.`); }}
                onError={setError}
              />
            )}
            {view === 'overview' && dashboard && (
              <Overview
                dashboard={dashboard}
                history={history ?? dashboard.history}
                setHistory={setHistory}
                onAddAccount={() => setShowAccountForm(true)}
              />
            )}
            {view === 'accounts' && dashboard && !selectedAccount && (
              <Accounts
                accounts={dashboard.accounts}
                onAddAccount={() => setShowAccountForm(true)}
                onSelectAccount={openAccountDetail}
              />
            )}
            {view === 'investments' && (
              <Investments
                accounts={investmentAccounts}
                holdings={holdings}
                imports={imports}
                initialFilter={investmentFilter}
                initialImportOpen={statementImportOpen}
                onImported={async message => { await load(); flash(message); }}
                onFilterChange={nextFilter => commitRoute({
                  view: 'investments',
                  accountId: null,
                  investmentFilter: nextFilter,
                  statementImportOpen: false,
                })}
              />
            )}
            {view === 'planning' && dashboard && <Planning startingBalance={dashboard.investments} onError={setError} />}
            {view === 'transactions' && (
              <Transactions transactions={transactions} onAdd={() => setShowTransactionForm(true)} onUpdated={async () => { await load(); }} onError={setError} />
            )}
            {view === 'connections' && <Connections onSynced={async message => { await load(); flash(message); }} onError={setError} />}
          </>
        )}
      </main>
      {showAccountForm && <AccountModal onClose={() => setShowAccountForm(false)} onCreated={async message => { setShowAccountForm(false); await load(); flash(message); }} />}
      {showTransactionForm && dashboard && <TransactionModal accounts={dashboard.accounts} onClose={() => setShowTransactionForm(false)} onCreated={async message => { setShowTransactionForm(false); await load(); flash(message); }} />}
    </div>
  );
}

function NavItem({ active, icon, label, onClick }: { active: boolean; icon: React.ReactNode; label: string; onClick: () => void }) {
  return <button className={active ? 'active' : ''} onClick={onClick}>{icon}<span>{label}</span></button>;
}

function Overview({ dashboard, history, setHistory, onAddAccount }: { dashboard: Dashboard; history: History; setHistory: (value: History) => void; onAddAccount: () => void }) {
  const [range, setRange] = useState<RangeKey>('ALL');
  const [accountId, setAccountId] = useState('all');
  const [historyLoading, setHistoryLoading] = useState(false);
  const visiblePoints = useMemo(() => filterHistory(history.points, range), [history.points, range]);
  const chartPoints = useMemo(
    () =>
      history.scope === 'overall'
        ? visiblePoints.filter(point => point.complete)
        : visiblePoints,
    [history.scope, visiblePoints],
  );
  const change = comparableChange(visiblePoints);
  const incomplete = visiblePoints.some(point => !point.complete);

  const chooseAccount = async (value: string) => {
    setAccountId(value);
    setHistoryLoading(true);
    try {
      setHistory(await api.get<History>(`/api/history${value === 'all' ? '' : `?account_id=${encodeURIComponent(value)}`}`));
    } finally {
      setHistoryLoading(false);
    }
  };

  return (
    <div className="page-stack">
      <section className="metric-grid">
        <MetricCard label="Net worth" value={dashboard.net_worth} detail="Assets minus liabilities" />
        <MetricCard label="Investments" value={dashboard.investments} tone="mint" detail="Across tracked investment accounts" />
        <MetricCard label="Total assets" value={dashboard.assets} tone="sky" detail="Cash, investments, and other assets" />
        <MetricCard label="Liabilities" value={dashboard.liabilities} tone="peach" detail="Credit cards, loans, and mortgages" />
      </section>

      <section className="panel hero-panel">
        <div className="panel-heading split">
          <div><p className="eyebrow">Growth over time</p><h2>{history.scope === 'account' ? history.account_name : 'Net worth history'}</h2></div>
          <div className="history-controls">
            <select value={accountId} onChange={event => void chooseAccount(event.target.value)} aria-label="History account">
              <option value="all">All accounts</option>
              {dashboard.accounts.map(account => <option key={account.id} value={account.id}>{account.name}</option>)}
            </select>
            <div className="range-control">{(['1M', '3M', '1Y', 'ALL'] as RangeKey[]).map(item => <button key={item} className={range === item ? 'active' : ''} onClick={() => setRange(item)}>{item}</button>)}</div>
          </div>
        </div>
        {visiblePoints.length ? (
          <>
            <div className="chart-summary">
              <div><span>Latest value</span><strong>{money.format(visiblePoints.at(-1)!.value)}</strong></div>
              <div><span>Comparable growth</span><strong className={change && change.amount < 0 ? 'negative' : 'positive'}>{change ? percent.format(change.percent) : '—'}</strong><small>{change ? money.format(change.amount) : 'Needs comparable history'}</small></div>
            </div>
            <div className={historyLoading ? 'faded' : ''}><WealthHistoryChart points={chartPoints} /></div>
            {incomplete && <div className="coverage-warning"><CircleDollarSign size={18} /><span>Earlier partial snapshots are omitted from the overall line because some currently tracked accounts had no value yet. Select an individual account to see its full available history.</span></div>}
          </>
        ) : (
          <EmptyState title="History begins with your first snapshot" description="Import a brokerage statement or add a current balance to start your timeline." action={<button className="button primary" onClick={onAddAccount}><Plus size={17} /> Add your first account</button>} />
        )}
      </section>
    </div>
  );
}

function Accounts({ accounts, onAddAccount, onSelectAccount }: { accounts: Account[]; onAddAccount: () => void; onSelectAccount: (accountId: string) => void }) {
  const max = Math.max(...accounts.map(account => Math.abs(account.net_worth_value)), 1);
  return (
    <div className="page-stack">
      <section className="panel accounts-panel">
        <div className="panel-heading">
          <p className="eyebrow">Account view</p>
          <h2>Everything you own and owe</h2>
          <p>Balances, freshness, and account details in one place.</p>
        </div>
        {accounts.length
          ? <div className="account-list">{accounts.map((account, index) => <AccountRow key={account.id} account={account} max={max} colorIndex={index} onClick={() => onSelectAccount(account.id)} />)}</div>
          : <EmptyState title="No accounts yet" description="Add an investment, bank, credit card, property, or loan account." action={<button className="button primary" onClick={onAddAccount}><Plus size={17} /> Add account</button>} />}
      </section>
    </div>
  );
}

function AccountRow({ account, max, colorIndex, onClick, selected = false, actionLabel }: { account: Account; max: number; colorIndex: number; onClick: () => void; selected?: boolean; actionLabel?: string }) {
  const freshness = accountFreshness(account.last_updated_date);
  const institution = account.institution || account.account_type.replaceAll('_', ' ');
  return <button type="button" className={`account-row${freshness.stale ? ' stale' : ''}${selected ? ' selected' : ''}`} onClick={onClick} aria-label={actionLabel ?? `Open ${account.name} account details`} aria-pressed={actionLabel ? selected : undefined}><div className={`account-icon color-${colorIndex % 5}`}>{account.account_kind === 'liability' ? <WalletCards /> : investmentTypes.has(account.account_type) ? <BarChart3 /> : <Landmark />}</div><div className="account-identity"><strong>{account.name}</strong><span title={account.last_updated_date ? `Source-of-truth date: ${statementDate(account.last_updated_date)}` : undefined}>{institution} · {freshness.label}</span>{freshness.stale && <small className="account-stale-note">Balance may be out of date — review and update this account.</small>}</div><div className="account-bar"><i style={{ width: `${Math.max(3, Math.abs(account.net_worth_value) / max * 100)}%` }} /></div><strong className={account.net_worth_value < 0 ? 'negative' : ''}>{money.format(account.net_worth_value)}</strong><ChevronRight size={18} /></button>;
}

function AccountDetail({ account, holdings, imports, onBack, onViewPortfolio, onUpdated, onDeleted, onError }: { account: Account; holdings: Holding[]; imports: ImportRecord[]; onBack: () => void; onViewPortfolio: (accountId: string, addStatement?: boolean) => void; onUpdated: () => Promise<void>; onDeleted: () => Promise<void>; onError: (message: string) => void }) {
  const [accountHistory, setAccountHistory] = useState<History | null>(null);
  const [editing, setEditing] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [range, setRange] = useState<RangeKey>('ALL');
  const investmentAccount = investmentTypes.has(account.account_type);
  const visiblePoints = useMemo(() => filterHistory(accountHistory?.points ?? [], range), [accountHistory?.points, range]);
  const change = comparableChange(visiblePoints);
  const costBasisHoldings = holdings.filter(holding => holding.cost_basis != null);
  const costBasis = costBasisHoldings.reduce((sum, holding) => sum + (holding.cost_basis ?? 0), 0);
  const freshness = accountFreshness(account.last_updated_date);

  useEffect(() => {
    let active = true;
    setHistoryLoading(true);
    void api.get<History>(`/api/history?account_id=${encodeURIComponent(account.id)}`)
      .then(nextHistory => { if (active) setAccountHistory(nextHistory); })
      .catch(loadError => { if (active) onError(loadError instanceof Error ? loadError.message : String(loadError)); })
      .finally(() => { if (active) setHistoryLoading(false); });
    return () => { active = false; };
  }, [account.id, onError]);

  return (
    <div className="page-stack account-detail">
      <div className="detail-toolbar">
        <button className="text-button detail-back" onClick={onBack}><ArrowLeft size={16} /> All accounts</button>
        <div className="detail-actions"><button className="button secondary" onClick={() => setEditing(true)}><Pencil size={16} /> Edit account</button>{investmentAccount && <><button className="button secondary" onClick={() => onViewPortfolio(account.id, true)}><FileUp size={17} /> Add new statement</button><button className="button primary" onClick={() => onViewPortfolio(account.id)}><BarChart3 size={17} /> View portfolio</button></>}</div>
      </div>

      {freshness.stale && <div className="account-stale-banner" role="note"><RefreshCw size={18} /><div><strong>This balance may be out of date</strong><span>{freshness.label}. {investmentAccount ? 'Add a recent statement to keep this account accurate.' : account.source === 'manual' ? 'Review the balance and update it if needed.' : 'Refresh its connection to pull in a current balance.'}</span></div>{investmentAccount ? <button className="button secondary" onClick={() => onViewPortfolio(account.id, true)}>Add statement</button> : account.source === 'manual' ? <button className="button secondary" onClick={() => setEditing(true)}>Update account</button> : null}</div>}

      <section className="account-detail-metrics">
        <article><span>{account.account_kind === 'liability' ? 'Amount owed' : 'Current balance'}</span><strong>{money.format(account.balance)}</strong><small title={account.last_updated_date ? `Source-of-truth date: ${statementDate(account.last_updated_date)}` : undefined}>{freshness.label}</small></article>
        <article><span>Account type</span><strong>{account.account_type.replaceAll('_', ' ')}</strong><small>{account.institution || 'No institution'}</small></article>
        <article><span>{investmentAccount ? 'Positions' : 'History points'}</span><strong>{investmentAccount ? holdings.length : accountHistory?.points.length ?? 0}</strong><small>{investmentAccount ? `${imports.length} statement${imports.length === 1 ? '' : 's'} imported` : 'Permanent daily snapshots'}</small></article>
        <article><span>{costBasisHoldings.length ? 'Reported cost basis' : 'Data source'}</span><strong>{costBasisHoldings.length ? money.format(costBasis) : account.source}</strong><small>{costBasisHoldings.length ? `${costBasisHoldings.length} of ${holdings.length} positions` : 'Stored locally'}</small></article>
      </section>

      <section className="panel hero-panel">
        <div className="panel-heading split"><div><p className="eyebrow">Account history</p><h2>{account.name} over time</h2><p>Statement values and daily market snapshots for this account only.</p></div><div className="range-control">{(['1M', '3M', '1Y', 'ALL'] as RangeKey[]).map(item => <button key={item} className={range === item ? 'active' : ''} onClick={() => setRange(item)}>{item}</button>)}</div></div>
        {historyLoading ? <div className="loading compact"><RefreshCw className="spin" /> Loading account history…</div> : visiblePoints.length ? <><div className="chart-summary"><div><span>Latest value</span><strong>{money.format(visiblePoints.at(-1)!.value)}</strong></div><div><span>Balance growth</span><strong className={change && change.amount < 0 ? 'negative' : 'positive'}>{change ? percent.format(change.percent) : '—'}</strong><small>{change ? money.format(change.amount) : 'Needs another snapshot'}</small></div></div><WealthHistoryChart points={visiblePoints} /></> : <EmptyState title="No account history yet" description="Add a balance or import a statement to create the first permanent point." />}
      </section>

      {investmentAccount && <section className="panel"><div className="panel-heading split"><div><p className="eyebrow">Portfolio breakdown</p><h2>Holdings</h2><p>{holdings.length} positions · {money.format(holdings.reduce((sum, holding) => sum + holding.current_value, 0))}</p></div><button className="button secondary" onClick={() => onViewPortfolio(account.id)}><BarChart3 size={17} /> Open in Investments</button></div>{holdings.length ? <HoldingsTable holdings={holdings} /> : <EmptyState title="No holdings imported" description="Add a brokerage statement to populate this account's positions." action={<button className="button primary" onClick={() => onViewPortfolio(account.id, true)}><FileUp size={17} /> Add new statement</button>} />}</section>}
      {editing && <AccountEditModal account={account} investmentAccount={investmentAccount} onClose={() => setEditing(false)} onSaved={async () => { setEditing(false); await onUpdated(); }} onDeleted={onDeleted} />}
    </div>
  );
}

function AccountEditModal({ account, investmentAccount, onClose, onSaved, onDeleted }: { account: Account; investmentAccount: boolean; onClose: () => void; onSaved: () => Promise<void>; onDeleted: () => Promise<void> }) {
  const [name, setName] = useState(account.name);
  const [institution, setInstitution] = useState(account.institution);
  const [accountType, setAccountType] = useState(account.account_type);
  const [kind, setKind] = useState<'asset' | 'liability'>(account.account_kind);
  const [tax, setTax] = useState(account.tax_treatment);
  const [balance, setBalance] = useState(String(account.balance));
  const [balanceDate, setBalanceDate] = useState(new Date().toISOString().slice(0, 10));
  const [balanceChanged, setBalanceChanged] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [saving, setSaving] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);
  const editableBalance = account.source === 'manual' && !investmentAccount;
  const typeChanged = (type: string) => {
    setAccountType(type);
    const liability = ['credit_card', 'mortgage', 'loan'].includes(type);
    setKind(liability ? 'liability' : 'asset');
    setTax(type === 'roth_ira' ? 'tax_free' : ['traditional_ira', '401k'].includes(type) ? 'tax_deferred' : 'taxable');
  };
  const save = async (event: FormEvent) => {
    event.preventDefault(); setSaving(true); setModalError(null);
    try {
      await api.put(`/api/accounts/${account.id}`, {
        name,
        institution,
        account_type: accountType,
        account_kind: kind,
        tax_treatment: tax,
        currency: account.currency,
        balance: editableBalance && balanceChanged ? Number(balance) : null,
        balance_date: editableBalance && balanceChanged ? balanceDate : null,
      });
      await onSaved();
    } catch (saveError) {
      setModalError(saveError instanceof Error ? saveError.message : String(saveError));
    } finally {
      setSaving(false);
    }
  };
  const remove = async () => {
    setSaving(true); setModalError(null);
    try {
      await api.delete(`/api/accounts/${account.id}`);
      await onDeleted();
    } catch (deleteError) {
      setModalError(deleteError instanceof Error ? deleteError.message : String(deleteError));
      setSaving(false);
    }
  };
  return <div className="modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}><section className="modal account-edit-modal"><button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="panel-heading"><p className="eyebrow">Account settings</p><h2>Edit {account.name}</h2><p>Update the account details or record a corrected current balance.</p></div>{modalError && <div className="inline-error">{modalError}</div>}<form className="modal-form" onSubmit={save}><label>Account name<input required autoFocus value={name} onChange={event => setName(event.target.value)} /></label><label>Institution<input value={institution} onChange={event => setInstitution(event.target.value)} /></label><label>Account type<AccountTypeSelect value={accountType} onChange={typeChanged} /></label>{editableBalance && <div className="two-columns"><label>Current balance<input required type="number" min="0" step="0.01" value={balance} onChange={event => { setBalance(event.target.value); setBalanceChanged(true); }} /></label><label>As of<input type="date" required value={balanceDate} onChange={event => { setBalanceDate(event.target.value); setBalanceChanged(true); }} /></label></div>}{account.source !== 'manual' && <div className="reset-note"><Link2 size={15} /><span>The connected provider controls this account’s balance. A future sync may refresh provider-owned details.</span></div>}<button className="button primary full" disabled={saving || !name.trim() || (editableBalance && balanceChanged && Number(balance) < 0)}>{saving ? <RefreshCw className="spin" size={17} /> : <Pencil size={17} />} Save changes</button></form><div className="danger-zone"><div><strong>Delete account</strong><span>Permanently removes its balance history, transactions, holdings, and retained statements.</span></div>{confirmDelete ? <div className="delete-confirm"><span>Delete “{account.name}” permanently?</span><button className="button secondary" disabled={saving} onClick={() => setConfirmDelete(false)}>Cancel</button><button className="button danger" disabled={saving} onClick={() => void remove()}>{saving ? <RefreshCw className="spin" size={16} /> : <Trash2 size={16} />} Delete permanently</button></div> : <button className="button danger-outline" type="button" onClick={() => setConfirmDelete(true)}><Trash2 size={16} /> Delete account</button>}</div></section></div>;
}

function HoldingsTable({ holdings, showAccount = false }: { holdings: Holding[]; showAccount?: boolean }) {
  return <div className="table-wrap"><table><thead><tr><th>Holding</th>{showAccount && <th>Account</th>}<th className="number">Quantity</th><th className="number">Price</th><th className="number">Value</th><th className="number">Cost basis</th></tr></thead><tbody>{holdings.map((holding, index) => <tr key={`${holding.account_id}-${holding.symbol}-${index}`}><td><strong>{holding.symbol}</strong><span>{holding.name}</span></td>{showAccount && <td>{holding.account_name}</td>}<td className="number">{holding.quantity.toLocaleString(undefined, { maximumFractionDigits: 6 })}</td><td className="number">{money.format(holding.current_price ?? holding.statement_price ?? 0)}<small>{holding.current_price ? `Quote ${holding.quote_date}` : `Statement ${holding.statement_date}`}</small></td><td className="number"><strong>{money.format(holding.current_value)}</strong></td><td className="number">{holding.cost_basis == null ? '—' : money.format(holding.cost_basis)}</td></tr>)}</tbody></table></div>;
}

function matchingBrokerageAccount(accounts: Account[], provider: string): string {
  const term = provider === 'schwab' ? 'schwab' : provider;
  return accounts.find(account => `${account.name} ${account.institution}`.toLowerCase().includes(term))?.id
    ?? accounts[0]?.id
    ?? '';
}

function brokerageProviderForAccount(account: Account | undefined): string {
  const label = `${account?.name ?? ''} ${account?.institution ?? ''}`.toLowerCase();
  if (label.includes('schwab')) return 'schwab';
  if (label.includes('fidelity')) return 'fidelity';
  return 'robinhood';
}

function Investments({ accounts, holdings, imports, initialFilter, initialImportOpen, onImported, onFilterChange }: { accounts: Account[]; holdings: Holding[]; imports: ImportRecord[]; initialFilter: string; initialImportOpen: boolean; onImported: (message: string) => Promise<void>; onFilterChange: (filter: string) => void }) {
  const [provider, setProvider] = useState('robinhood');
  const [accountId, setAccountId] = useState(() => matchingBrokerageAccount(accounts, 'robinhood'));
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [filter, setFilter] = useState(initialFilter);
  const [showImport, setShowImport] = useState(initialImportOpen);
  const [lastImport, setLastImport] = useState<StatementImportResult | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [portfolioHistory, setPortfolioHistory] = useState<History | null>(null);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [range, setRange] = useState<RangeKey>('ALL');
  const [compareSpy, setCompareSpy] = useState(false);
  const [benchmark, setBenchmark] = useState<BenchmarkHistory | null>(null);
  const [benchmarkLoading, setBenchmarkLoading] = useState(false);
  const [benchmarkError, setBenchmarkError] = useState<string | null>(null);
  const importResultRef = useRef<HTMLElement | null>(null);
  useEffect(() => { if (!accountId && accounts[0]) setAccountId(accounts[0].id); }, [accountId, accounts]);
  useEffect(() => {
    setShowImport(initialImportOpen);
  }, [initialImportOpen]);
  useEffect(() => {
    setFilter(initialFilter);
    if (initialFilter !== 'all') {
      const selected = accounts.find(account => account.id === initialFilter);
      setAccountId(initialFilter);
      setProvider(brokerageProviderForAccount(selected));
      setFile(null);
    }
  }, [accounts, initialFilter]);

  useEffect(() => {
    if (!lastImport || !showImport) return;
    const frame = window.requestAnimationFrame(() => {
      importResultRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [lastImport, showImport]);

  useEffect(() => {
    let active = true;
    setHistoryLoading(true);
    setHistoryError(null);
    setBenchmark(null);
    void api.get<History>(`/api/investments/history${filter === 'all' ? '' : `?account_id=${encodeURIComponent(filter)}`}`)
      .then(nextHistory => { if (active) setPortfolioHistory(nextHistory); })
      .catch(loadError => { if (active) setHistoryError(loadError instanceof Error ? loadError.message : String(loadError)); })
      .finally(() => { if (active) setHistoryLoading(false); });
    return () => { active = false; };
  }, [filter, imports]);

  useEffect(() => {
    if (!compareSpy || !portfolioHistory?.points.length) return;
    const benchmarkPortfolio = portfolioHistory.scope === 'overall'
      ? portfolioHistory.points.filter(point => point.complete)
      : portfolioHistory.points;
    if (!benchmarkPortfolio.length) return;
    let active = true;
    setBenchmarkLoading(true);
    setBenchmarkError(null);
    const startDate = benchmarkPortfolio[0].date;
    const endDate = benchmarkPortfolio.at(-1)!.date;
    void api.get<BenchmarkHistory>(`/api/benchmarks/spy?start_date=${encodeURIComponent(startDate)}&end_date=${encodeURIComponent(endDate)}`)
      .then(nextBenchmark => { if (active) setBenchmark(nextBenchmark); })
      .catch(loadError => { if (active) setBenchmarkError(loadError instanceof Error ? loadError.message : String(loadError)); })
      .finally(() => { if (active) setBenchmarkLoading(false); });
    return () => { active = false; };
  }, [compareSpy, portfolioHistory]);

  const selectedAccount = filter === 'all' ? null : accounts.find(account => account.id === filter) ?? null;
  const selectedHoldings = selectedAccount ? holdings.filter(item => item.account_id === selectedAccount.id) : [];
  const visibleImports = selectedAccount ? imports.filter(item => item.account_id === selectedAccount.id) : imports;
  const visiblePoints = useMemo(() => filterHistory(portfolioHistory?.points ?? [], range), [portfolioHistory?.points, range]);
  const chartPoints = useMemo(
    () => portfolioHistory?.scope === 'overall' ? visiblePoints.filter(point => point.complete) : visiblePoints,
    [portfolioHistory?.scope, visiblePoints],
  );
  const change = comparableChange(chartPoints);
  const comparison = useMemo(
    () => compareHistoryToBenchmark(chartPoints, benchmark?.points ?? []),
    [benchmark?.points, chartPoints],
  );
  const latestComparison = comparison.at(-1);
  const incomplete = visiblePoints.some(point => !point.complete);
  const accountMax = Math.max(...accounts.map(account => Math.abs(account.net_worth_value)), 1);
  const portfolioTotal = accounts.reduce((sum, account) => sum + account.net_worth_value, 0);

  const chooseFilter = (nextFilter: string) => {
    setFilter(nextFilter);
    setRange('ALL');
    setBenchmark(null);
    onFilterChange(nextFilter);
  };

  const openImporter = () => {
    if (selectedAccount) {
      setAccountId(selectedAccount.id);
      setProvider(brokerageProviderForAccount(selectedAccount));
    }
    setFile(null);
    setImportError(null);
    setShowImport(true);
  };

  const upload = async (event: FormEvent) => {
    event.preventDefault();
    if (!file || !accountId) return;
    setUploading(true);
    setImportError(null);
    try {
      const body = new FormData();
      body.set('account_id', accountId);
      body.set('provider', provider);
      body.set('statement_date', date);
      body.set('statement', file);
      const result = await api.upload<StatementImportResult>('/api/imports', body);
      setFile(null);
      setLastImport(result);
      const estimatedDays = result.history_backfill.provisional_count ?? 0;
      const projectedDays = result.history_backfill.projected_count ?? 0;
      const historyMessage = result.history_backfill.point_count
        ? ` Calculated ${result.history_backfill.point_count} daily account values.${projectedDays ? ` ${projectedDays} dates are estimates based on their preceding CSV holdings snapshot and Yahoo closing prices.` : ''}${estimatedDays ? ` ${estimatedDays} dates after ${statementDate(result.statement_date)} are estimates using those holdings and Yahoo closing prices; the next Robinhood statement can reconcile them.` : ''}`
        : '';
      const pricingWarning = result.history_backfill.errors.length
        ? ` ${result.history_backfill.errors.length} ticker${result.history_backfill.errors.length === 1 ? '' : 's'} could not be priced and kept a statement or trade value.`
        : '';
      const sourceAccount = result.source_account_name ? ` from ${result.source_account_name}` : '';
      await onImported(`${result.provider === 'robinhood' ? `Imported ${result.position_count} positions and ${result.activity_count} statement entries` : `Imported a ${result.position_count}-position holdings snapshot${sourceAccount}`} totaling ${money.format(result.total_value)} as of ${result.statement_date}. ${explainReconciliation(result.reconciliation, result.provider)}${historyMessage}${pricingWarning}`);
    } catch (uploadError) {
      setImportError(uploadError instanceof Error ? uploadError.message : String(uploadError));
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="page-stack">
      {showImport && (
        <section className="panel import-panel">
          <div className="panel-heading split">
            <div><p className="eyebrow">Monthly workflow</p><h2>Import a brokerage statement</h2><p>Statements are authoritative. Robinhood activity reconstructs daily holdings while Yahoo supplies historical closing prices.</p></div>
            <button className="icon-button" onClick={() => setShowImport(false)} aria-label="Close statement importer"><X size={18} /></button>
          </div>
          {accounts.length ? (
            <form className="import-form" onSubmit={upload}>
              <label>Brokerage<select value={provider} onChange={event => { const nextProvider = event.target.value; setProvider(nextProvider); setAccountId(matchingBrokerageAccount(accounts, nextProvider)); setFile(null); setImportError(null); }}><option value="robinhood">Robinhood PDF</option><option value="fidelity">Fidelity CSV</option><option value="schwab">Schwab CSV</option></select></label>
              <label>Account<select value={accountId} onChange={event => setAccountId(event.target.value)}>{accounts.map(account => <option key={account.id} value={account.id}>{account.name}</option>)}</select></label>
              <StatementDateField provider={provider} value={date} onChange={setDate} />
              <StatementFileDrop provider={provider} file={file} onFile={nextFile => { setImportError(null); setFile(nextFile); }} onRejected={message => { setFile(null); setImportError(message); }} />
              <button className="button primary" disabled={!file || uploading}>{uploading ? <><RefreshCw className="spin" size={17} /> Saving and pricing…</> : <><FileUp size={17} /> Import statement</>}</button>
            </form>
          ) : <EmptyState title="Create an investment account first" description="Add a taxable brokerage, IRA, or 401(k), then return here to import its statement." />}
          {importError && <div className="inline-error">{importError}</div>}
        </section>
      )}

      {lastImport && (
        <section ref={importResultRef} className={`reconciliation-banner${lastImport.provider === 'robinhood' && lastImport.reconciliation.difference_count ? ' adjusted' : ''}`}>
          <ShieldCheck size={21} />
          <div>
            <strong>{lastImport.provider === 'robinhood' ? (lastImport.reconciliation.difference_count ? 'Statement values used to correct differences' : 'Statement matched') : 'CSV holdings anchor saved'}</strong>
            <span>{explainReconciliation(lastImport.reconciliation, lastImport.provider)}</span>
            <small>{lastImport.history_backfill.point_count} daily account values calculated. {lastImport.provider === 'robinhood' ? `${lastImport.history_backfill.provisional_count ?? 0} dates after ${statementDate(lastImport.statement_date)} are estimates until activity from the next Robinhood statement can reconcile them.` : `${lastImport.history_backfill.projected_count ?? 0} dates are estimates based on the preceding CSV holdings snapshot and Yahoo closing prices.`}</small>
            {lastImport.provider === 'robinhood' && lastImport.reconciliation.quantity_differences.length > 0 && <ul>{lastImport.reconciliation.quantity_differences.slice(0, 5).map(item => <li key={item.symbol}><b>{item.symbol}</b>: calculated {item.calculated_quantity.toLocaleString()}, statement {item.statement_quantity.toLocaleString()}</li>)}</ul>}
            {lastImport.provider === 'robinhood' && Math.abs(lastImport.reconciliation.cash_difference) > 0.02 && <small>Cash reconciliation adjustment: {money.format(lastImport.reconciliation.cash_difference)}</small>}
          </div>
          <button className="icon-button" onClick={() => setLastImport(null)} aria-label="Dismiss reconciliation result"><X size={17} /></button>
        </section>
      )}

      <section className="panel hero-panel investment-history-panel">
        <div className="panel-heading split">
          <div><p className="eyebrow">Investment history</p><h2>{selectedAccount ? `${selectedAccount.name} over time` : 'All investments over time'}</h2><p>{selectedAccount ? 'Account holdings valued from statement anchors and daily market closes.' : `${accounts.length} investment accounts · ${money.format(portfolioTotal)}`}</p></div>
          <button className="button primary" onClick={openImporter}><FileUp size={17} /> Add new statement</button>
        </div>
        <div className="investment-history-toolbar">
          <select value={filter} onChange={event => chooseFilter(event.target.value)} aria-label="Investment history account">
            <option value="all">All investments</option>
            {accounts.map(account => <option key={account.id} value={account.id}>{account.name}</option>)}
          </select>
          <button type="button" className={`benchmark-toggle${compareSpy ? ' active' : ''}`} aria-pressed={compareSpy} onClick={() => setCompareSpy(current => !current)}><LineChart size={16} /> Compare to SPY</button>
          <div className="range-control">{(['1M', '3M', '1Y', 'ALL'] as RangeKey[]).map(item => <button key={item} className={range === item ? 'active' : ''} onClick={() => setRange(item)}>{item}</button>)}</div>
        </div>
        {historyError && <div className="inline-error">{historyError}</div>}
        {historyLoading ? <div className="loading compact"><RefreshCw className="spin" /> Loading investment history…</div> : chartPoints.length ? (
          <>
            <div className={`chart-summary${compareSpy ? ' benchmark-summary' : ''}`}>
              <div><span>Latest value</span><strong>{money.format(chartPoints.at(-1)!.value)}</strong></div>
              {compareSpy && latestComparison ? <>
                <div><span>Your growth</span><strong className={latestComparison.portfolio_growth < 0 ? 'negative' : 'positive'}>{percent.format(latestComparison.portfolio_growth)}</strong></div>
                <div><span>SPY growth</span><strong className={latestComparison.benchmark_growth < 0 ? 'negative' : 'positive'}>{percent.format(latestComparison.benchmark_growth)}</strong></div>
                <div><span>Difference</span><strong className={latestComparison.portfolio_growth - latestComparison.benchmark_growth < 0 ? 'negative' : 'positive'}>{percent.format(latestComparison.portfolio_growth - latestComparison.benchmark_growth)}</strong></div>
              </> : <div><span>Balance growth</span><strong className={change && change.amount < 0 ? 'negative' : 'positive'}>{change ? percent.format(change.percent) : '—'}</strong><small>{change ? money.format(change.amount) : 'Needs comparable history'}</small></div>}
            </div>
            {compareSpy && comparison.length ? <BenchmarkComparisonChart points={comparison} /> : <WealthHistoryChart points={chartPoints} />}
            {compareSpy && benchmarkLoading && <div className="benchmark-note"><RefreshCw className="spin" size={13} /> Loading SPY adjusted closes from Yahoo…</div>}
            {compareSpy && benchmarkError && <div className="inline-error">{benchmarkError}</div>}
            {compareSpy && comparison.length > 0 && <div className="benchmark-note"><CircleDollarSign size={14} /> SPY uses Yahoo adjusted closes. Your line is balance growth, so deposits and withdrawals affect the comparison.</div>}
            {incomplete && !selectedAccount && <div className="coverage-warning"><CircleDollarSign size={18} /><span>The combined line begins once every currently tracked investment account has a value. Select an account below to see its full available history.</span></div>}
          </>
        ) : <EmptyState title="History begins with your first statement" description="Import a brokerage statement to create the first investment anchor." action={<button className="button primary" onClick={openImporter}><FileUp size={17} /> Add new statement</button>} />}
      </section>

      <section className="panel">
        <div className="panel-heading split">
          <div><p className="eyebrow">Account breakdown</p><h2>Investment accounts</h2><p>Choose an account to see its own time series and current holdings.</p></div>
          {selectedAccount && <button className="button secondary" onClick={() => chooseFilter('all')}><BarChart3 size={16} /> View combined</button>}
        </div>
        {accounts.length ? <div className="account-list">{accounts.map((account, index) => <AccountRow key={account.id} account={account} max={accountMax} colorIndex={index} selected={selectedAccount?.id === account.id} actionLabel={`Show ${account.name} investment history and holdings`} onClick={() => chooseFilter(account.id)} />)}</div> : <EmptyState title="No investment accounts yet" description="Add a brokerage, IRA, or 401(k) account to begin." />}
      </section>

      {selectedAccount && <section className="panel">
        <div className="panel-heading split">
          <div><p className="eyebrow">Account holdings</p><h2>{selectedAccount.name}</h2><p>{selectedHoldings.length} positions · {money.format(selectedHoldings.reduce((sum, holding) => sum + holding.current_value, 0))}</p></div>
          <button className="button secondary" onClick={openImporter}><FileUp size={17} /> Add statement</button>
        </div>
        {selectedHoldings.length ? <HoldingsTable holdings={selectedHoldings} /> : <EmptyState title="No holdings imported" description="Add a new statement to populate this account." action={<button className="button primary" onClick={openImporter}><FileUp size={17} /> Add new statement</button>} />}
      </section>}

      <section className="panel">
        <div className="panel-heading"><p className="eyebrow">Audit trail</p><h2>{selectedAccount ? `${selectedAccount.name} statements` : 'Statement history'}</h2></div>
        {visibleImports.length ? <div className="import-history">{visibleImports.map(item => <div key={item.id}><div className="file-badge"><FileUp size={18} /></div><div><strong>{item.account_name}</strong><span>{item.provider} · {item.source_file_name}</span><small>{explainReconciliation(item.reconciliation, item.provider)}</small></div><span>{item.statement_date}</span><strong>{money.format(item.total_value)}</strong></div>)}</div> : <EmptyState title="No statements yet" description="Every successful import will appear here with its original date, reconciliation, and total." />}
      </section>
    </div>
  );
}

function Planning({ startingBalance, onError }: { startingBalance: number; onError: (message: string) => void }) {
  const [parameters, setParameters] = useState({ current_age: 35, retirement_age: 65, end_age: 95, starting_balance: startingBalance, annual_contribution: 24000, annual_spending: 80000, annual_return: 0.06, inflation_rate: 0.025, withdrawal_rate: 0.04, social_security_annual: 30000, social_security_age: 67 });
  const [projection, setProjection] = useState<Projection | null>(null);
  const update = (key: keyof typeof parameters, value: string) => setParameters(current => ({ ...current, [key]: Number(value) }));
  const calculate = useCallback(async () => { try { setProjection(await api.post<Projection>('/api/planning/project', parameters)); } catch (projectError) { onError(projectError instanceof Error ? projectError.message : String(projectError)); } }, [onError, parameters]);
  useEffect(() => { void calculate(); }, []); // Initial baseline; later changes are user-triggered.
  return <div className="planning-layout"><section className="panel assumptions"><div className="panel-heading"><p className="eyebrow">Scenario assumptions</p><h2>Retirement model</h2><p>All values are in today's plan; spending is inflated annually in the projection.</p></div><div className="form-grid"><NumberField label="Current age" value={parameters.current_age} onChange={value => update('current_age', value)} /><NumberField label="Retirement age" value={parameters.retirement_age} onChange={value => update('retirement_age', value)} /><NumberField label="Current invested balance" value={parameters.starting_balance} onChange={value => update('starting_balance', value)} money /><NumberField label="Annual contributions" value={parameters.annual_contribution} onChange={value => update('annual_contribution', value)} money /><NumberField label="Annual retirement spending" value={parameters.annual_spending} onChange={value => update('annual_spending', value)} money /><NumberField label="Social Security / pension" value={parameters.social_security_annual} onChange={value => update('social_security_annual', value)} money /><NumberField label="Expected return" value={parameters.annual_return * 100} onChange={value => update('annual_return', String(Number(value) / 100))} suffix="%" step="0.1" /><NumberField label="Inflation" value={parameters.inflation_rate * 100} onChange={value => update('inflation_rate', String(Number(value) / 100))} suffix="%" step="0.1" /><NumberField label="Withdrawal rate" value={parameters.withdrawal_rate * 100} onChange={value => update('withdrawal_rate', String(Number(value) / 100))} suffix="%" step="0.1" /></div><button className="button primary full" onClick={() => void calculate()}><Target size={18} /> Recalculate scenario</button><p className="disclaimer">Planning estimates are educational, not financial advice. This deterministic model does not yet include taxes, sequence-of-returns risk, or Monte Carlo simulation.</p></section><section className="panel projection-panel"><div className="panel-heading"><p className="eyebrow">Long-range view</p><h2>Projected path</h2></div>{projection ? <><div className="projection-stats"><div><span>Financial independence</span><strong>{projection.fi_age ?? 'Not reached'}</strong><small>{projection.fi_age ? 'Projected age' : 'Under these assumptions'}</small></div><div><span>At retirement</span><strong>{compactMoney.format(projection.retirement_balance)}</strong><small>Target {compactMoney.format(projection.target_at_retirement)}</small></div><div><span>At age {parameters.end_age}</span><strong>{compactMoney.format(projection.ending_balance)}</strong><small>{projection.depleted_age ? `Depleted at ${projection.depleted_age}` : 'Portfolio remains funded'}</small></div></div><ProjectionChart points={projection.points} /></> : <EmptyState title="Set your assumptions" description="Calculate the scenario to see your projected portfolio and target." />}</section></div>;
}

function NumberField({ label, value, onChange, money: isMoney, suffix, step = '1' }: { label: string; value: number; onChange: (value: string) => void; money?: boolean; suffix?: string; step?: string }) { return <label className="number-field"><span>{label}</span><div>{isMoney && <i>$</i>}<input type="number" value={value} step={step} onChange={event => onChange(event.target.value)} />{suffix && <i>{suffix}</i>}</div></label>; }

function Transactions({ transactions, onAdd, onUpdated, onError }: { transactions: Transaction[]; onAdd: () => void; onUpdated: () => Promise<void>; onError: (message: string) => void }) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [selectedMonth, setSelectedMonth] = useState(currentMonthKey());
  const save = async (item: Transaction) => { const group = drafts[item.id] ?? item.group; if (group === item.group) return; try { await api.patch(`/api/transactions/${item.id}/group?group=${encodeURIComponent(group)}`); await onUpdated(); } catch (updateError) { onError(updateError instanceof Error ? updateError.message : String(updateError)); } };
  const months = useMemo(() => availableTransactionMonths(transactions, currentMonthKey()), [transactions]);
  const summary = useMemo(() => summarizeTransactionMonth(transactions, selectedMonth), [selectedMonth, transactions]);
  const previousMonth = shiftMonth(selectedMonth, -1);
  const previousSummary = useMemo(() => summarizeTransactionMonth(transactions, previousMonth), [previousMonth, transactions]);
  const trend = useMemo(() => monthlySpendingTrend(transactions, selectedMonth), [selectedMonth, transactions]);
  const earliestMonth = months.at(-1) ?? selectedMonth;
  const latestMonth = months[0] ?? selectedMonth;
  const comparison = previousSummary.spent > 0 ? (summary.spent - previousSummary.spent) / previousSummary.spent : null;
  const comparisonAmount = summary.spent - previousSummary.spent;
  const selectedLabel = monthLabel(selectedMonth);
  return <div className="page-stack transaction-page">
    <section className="panel transaction-month-panel" data-testid="transaction-month-summary">
      <div className="month-toolbar">
        <div><p className="eyebrow">Monthly activity</p><h2>{selectedLabel}</h2><p>Review spending without changing any account balance or net-worth history.</p></div>
        <div className="month-picker">
          <button className="icon-button" aria-label="Previous month" disabled={selectedMonth <= earliestMonth} onClick={() => setSelectedMonth(shiftMonth(selectedMonth, -1))}><ChevronLeft size={17} /></button>
          <select aria-label="Transaction month" value={selectedMonth} onChange={event => setSelectedMonth(event.target.value)}>{months.map(month => <option value={month} key={month}>{monthLabel(month)}</option>)}</select>
          <button className="icon-button" aria-label="Next month" disabled={selectedMonth >= latestMonth} onClick={() => setSelectedMonth(shiftMonth(selectedMonth, 1))}><ChevronRight size={17} /></button>
        </div>
      </div>
      <div className="transaction-kpis">
        <article className="lavender"><span>Total spent</span><strong>{money.format(summary.spent)}</strong><small>Expenses in {selectedLabel}</small></article>
        <article className="sky"><span>Transactions</span><strong>{summary.transactions.length}</strong><small>{summary.categories.length} spending {summary.categories.length === 1 ? 'category' : 'categories'}</small></article>
        <article className="peach"><span>vs {monthLabel(previousMonth, 'short')}</span><strong>{comparison === null ? '—' : percent.format(comparison)}</strong><small>{comparison === null ? `No spending in ${monthLabel(previousMonth)}` : `${money.format(comparisonAmount)} month over month`}</small></article>
      </div>
    </section>

    <div className="transaction-insights">
      <section className="panel" data-testid="monthly-spending-trend">
        <div className="panel-heading"><p className="eyebrow">Six-month trend</p><h2>Spending over time</h2><p>Monthly expense totals through {selectedLabel}.</p></div>
        <MonthlySpendingChart points={trend} selectedMonth={selectedMonth} />
      </section>
      <section className="panel" data-testid="category-breakdown">
        <div className="panel-heading"><p className="eyebrow">Category mix</p><h2>Where it went</h2><p>{summary.categories.length ? `${summary.categories.length} categories in ${selectedLabel}` : `No expenses in ${selectedLabel}`}</p></div>
        {summary.categories.length ? <div className="category-breakdown"><CategoryBreakdownChart items={summary.categories} /><div className="category-list">{summary.categories.map((item, index) => <div key={item.category}><i className={`category-dot color-${index % 5}`} /><span><strong>{item.category}</strong><small>{sharePercent.format(item.share)} of spending</small></span><strong>{money.format(item.total)}</strong></div>)}</div></div> : <div className="insight-empty"><CircleDollarSign size={24} /><span>Expenses added for this month will appear here.</span></div>}
      </section>
    </div>

    <section className="panel" data-testid="transaction-ledger"><div className="panel-heading split"><div><p className="eyebrow">Spending ledger</p><h2>Transactions and categories</h2><p>{summary.transactions.length ? `${summary.transactions.length} entries in ${selectedLabel}. Edit a category inline.` : `No entries in ${selectedLabel}.`} Entries never change account balances or net worth.</p></div><button className="button primary" onClick={onAdd}><Plus size={17} /> Add transaction</button></div>{summary.transactions.length ? <div className="table-wrap"><table className="transactions-table"><thead><tr><th>Date</th><th>Payee</th><th>Account</th><th>Category</th><th className="number">Amount</th></tr></thead><tbody>{summary.transactions.map(item => <tr key={item.id}><td className="transaction-date-cell">{item.date}</td><td className="transaction-payee-cell"><strong>{item.payee || 'Unlabeled transaction'}</strong>{item.pending && <small>Pending</small>}</td><td className="transaction-account-cell">{item.account_name}</td><td className="transaction-category-cell"><input aria-label={`Category for ${item.payee || 'transaction'}`} className="group-input" value={drafts[item.id] ?? item.group} onChange={event => setDrafts(current => ({ ...current, [item.id]: event.target.value }))} onBlur={() => void save(item)} /></td><td className={`number transaction-amount-cell ${item.amount < 0 ? 'negative' : 'positive'}`}>{money.format(item.amount)}</td></tr>)}</tbody></table></div> : <EmptyState title={`No transactions in ${selectedLabel}`} description="Choose another month or add a purchase, payment, or deposit." action={<button className="button primary" onClick={onAdd}><Plus size={17} /> Add transaction</button>} />}</section>
  </div>;
}

const defaultCategories = [
  'Groceries', 'Dining', 'Housing', 'Utilities', 'Transportation', 'Shopping',
  'Health', 'Entertainment', 'Travel', 'Subscriptions', 'Insurance', 'Taxes',
  'Education', 'Gifts', 'Income', 'Transfer', 'Other',
];

function TransactionModal({ accounts, onClose, onCreated }: { accounts: Account[]; onClose: () => void; onCreated: (message: string) => Promise<void> }) {
  const eligible = accounts.filter(account => !investmentTypes.has(account.account_type) && account.account_type !== 'property');
  const preferred = eligible.find(account => account.account_kind === 'liability') ?? eligible[0];
  const [accountId, setAccountId] = useState(preferred?.id ?? '');
  const [direction, setDirection] = useState<'expense' | 'income'>('expense');
  const [amount, setAmount] = useState('');
  const [payee, setPayee] = useState('');
  const [category, setCategory] = useState('Groceries');
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [saving, setSaving] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);
  const selected = eligible.find(account => account.id === accountId);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true); setModalError(null);
    try {
      await api.post('/api/transactions', {
        account_id: accountId,
        date,
        amount: Number(amount),
        direction,
        payee,
        group: category,
        notes: '',
      });
      const action = direction === 'expense' ? 'Expense' : selected?.account_kind === 'liability' ? 'Payment' : 'Income';
      await onCreated(`${action} added to ${selected?.name ?? 'account'}.`);
    } catch (createError) {
      setModalError(createError instanceof Error ? createError.message : String(createError));
    } finally {
      setSaving(false);
    }
  };
  const chooseDirection = (next: 'expense' | 'income') => {
    setDirection(next);
    if (next === 'income' && category === 'Groceries') setCategory(selected?.account_kind === 'liability' ? 'Transfer' : 'Income');
  };
  return <div className="modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}><section className="modal transaction-modal"><button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="panel-heading"><p className="eyebrow">Quick entry</p><h2>Add transaction</h2><p>This entry is for budgeting only. Account balances update separately through statements, syncs, or manual balance changes.</p></div>{modalError && <div className="inline-error">{modalError}</div>}{eligible.length ? <form className="modal-form" onSubmit={submit}><div className="transaction-direction" role="group" aria-label="Transaction direction"><button type="button" className={direction === 'expense' ? 'active' : ''} onClick={() => chooseDirection('expense')}><ArrowDownRight size={16} /> Expense</button><button type="button" className={direction === 'income' ? 'active' : ''} onClick={() => chooseDirection('income')}><ArrowUpRight size={16} /> {selected?.account_kind === 'liability' ? 'Payment' : 'Income'}</button></div><label>Amount<div className="quick-amount"><span>$</span><input required autoFocus inputMode="decimal" type="number" min="0.01" step="0.01" value={amount} onChange={event => setAmount(event.target.value)} placeholder="0.00" /></div></label><label>Merchant or description<input required value={payee} onChange={event => setPayee(event.target.value)} placeholder="Coffee shop" /></label><div className="two-columns"><label>Account<select required value={accountId} onChange={event => setAccountId(event.target.value)}>{eligible.map(account => <option key={account.id} value={account.id}>{account.name}</option>)}</select></label><label>Category<select value={category} onChange={event => setCategory(event.target.value)}>{defaultCategories.map(item => <option key={item} value={item}>{item}</option>)}</select></label></div><label className="transaction-date">Date<input type="date" required value={date} max={new Date().toISOString().slice(0, 10)} onChange={event => setDate(event.target.value)} /></label><button className="button primary full" disabled={saving || !amount || !payee.trim() || !accountId}>{saving ? <RefreshCw className="spin" size={17} /> : <ReceiptText size={17} />} Save transaction</button></form> : <EmptyState title="Add a spending account first" description="Create a checking, savings, credit card, loan, or other manual account before adding transactions." />}</section></div>;
}

function Connections({ onSynced, onError }: { onSynced: (message: string) => Promise<void>; onError: (message: string) => void }) {
  const [status, setStatus] = useState<SimpleFinStatus | null>(null);
  const [token, setToken] = useState('');
  const [accounts, setAccounts] = useState<SimpleFinAccount[]>([]);
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [accountTypes, setAccountTypes] = useState<Record<string, string>>({});
  const [syncing, setSyncing] = useState(false);
  const loadStatus = useCallback(async () => {
    try {
      setStatus(await api.get<SimpleFinStatus>('/api/connections/simplefin/status'));
    } catch (error) {
      onError(error instanceof Error ? error.message : String(error));
    }
  }, [onError]);
  useEffect(() => { void loadStatus(); }, [loadStatus]);

  const showAccounts = (next: SimpleFinAccount[]) => {
    setAccounts(next);
    setSelected(Object.fromEntries(next.map(account => [account.external_id, !account.linked])));
    setAccountTypes(Object.fromEntries(next.map(account => [
      account.external_id,
      /credit|card/i.test(account.name) ? 'credit_card' : 'checking',
    ])));
  };
  const discover = async () => {
    setSyncing(true);
    try { showAccounts(await api.get<SimpleFinAccount[]>('/api/connections/simplefin/accounts')); }
    catch (error) { onError(error instanceof Error ? error.message : String(error)); }
    finally { setSyncing(false); }
  };
  const setup = async (event: FormEvent) => {
    event.preventDefault();
    setSyncing(true);
    try {
      const result = await api.post<{ status: SimpleFinStatus; accounts: SimpleFinAccount[] }>('/api/connections/simplefin/setup', { setup_token: token });
      setToken(''); setStatus(result.status); showAccounts(result.accounts);
    } catch (error) { onError(error instanceof Error ? error.message : String(error)); }
    finally { setSyncing(false); }
  };
  const link = async () => {
    const chosen = accounts.filter(account => selected[account.external_id] && !account.linked);
    if (!chosen.length) { onError('Select at least one account to link.'); return; }
    setSyncing(true);
    try {
      const result = await api.post<{ accounts_linked: number }>('/api/connections/simplefin/link', {
        accounts: chosen.map(account => ({ external_id: account.external_id, account_type: accountTypes[account.external_id] ?? 'checking' })),
      });
      await loadStatus(); await onSynced(`Linked ${result.accounts_linked} SimpleFIN account${result.accounts_linked === 1 ? '' : 's'}.`); await discover();
    } catch (error) { onError(error instanceof Error ? error.message : String(error)); setSyncing(false); }
  };
  const sync = async () => {
    setSyncing(true);
    try {
      const result = await api.post<{ accounts_synced: number; transactions_synced: number }>('/api/connections/simplefin/sync');
      await onSynced(`Synchronized ${result.accounts_synced} accounts and ${result.transactions_synced} transactions directly from SimpleFIN.`);
    } catch (error) { onError(error instanceof Error ? error.message : String(error)); }
    finally { setSyncing(false); }
  };
  const disconnect = async () => {
    setSyncing(true);
    try { await api.post('/api/connections/simplefin/disconnect'); setAccounts([]); await loadStatus(); await onSynced('SimpleFIN disconnected. Existing local history was preserved.'); }
    catch (error) { onError(error instanceof Error ? error.message : String(error)); }
    finally { setSyncing(false); }
  };

  return <div className="page-stack"><div className="connections-grid"><section className="panel connection-card"><div className="connection-logo simplefin"><CloudCog /></div><div className="panel-heading"><p className="eyebrow">Banks and credit cards</p><h2>SimpleFIN</h2><p>Connect North American accounts directly. Local Finance claims the one-time token server-side and never sends the resulting credential back to the browser.</p></div><div className={`connection-status ${status?.configured ? 'connected' : ''}`}><i />{status?.message ?? 'Checking connection…'}</div>{status?.configured ? <><div className="connection-actions"><button className="button primary" disabled={syncing || status.linked_accounts === 0} onClick={() => void sync()}>{syncing ? <RefreshCw className="spin" size={17} /> : <RefreshCw size={17} />} Sync linked accounts</button><button className="button secondary" disabled={syncing} onClick={() => void discover()}><Landmark size={17} /> Manage accounts</button></div><button className="text-button danger" disabled={syncing} onClick={() => void disconnect()}>Disconnect provider</button></> : <form className="connection-form" onSubmit={setup}><label>One-time setup token<input type="password" autoComplete="off" value={token} onChange={event => setToken(event.target.value)} placeholder="Paste the token from SimpleFIN Bridge" /></label><button className="button primary full" disabled={syncing || !token.trim()}>{syncing ? <RefreshCw className="spin" size={17} /> : <Link2 size={17} />} Connect SimpleFIN</button></form>}<div className="env-hint"><strong>How it works</strong><span>Create and link institutions at SimpleFIN Bridge, then generate a one-time app token. The provider currently refreshes source data about once per day and generally exposes up to 90 days of transactions.</span><a href="https://bridge.simplefin.org/" target="_blank" rel="noreferrer">Open SimpleFIN Bridge</a></div></section><section className="panel connection-card"><div className="connection-logo yahoo"><LineChart /></div><div className="panel-heading"><p className="eyebrow">Market data</p><h2>Yahoo Finance</h2><p>Daily end-of-day pricing for supported public ticker symbols. Statement values remain preserved for auditability.</p></div><div className="connection-status connected"><i />Configured without an API key</div><div className="env-hint"><strong>Provider-ready design</strong><code>QUOTE_PROVIDER=yahoo</code><code>FINNHUB_API_KEY=</code><span>Add another quote adapter later without changing portfolio storage.</span></div></section></div>{accounts.length > 0 && <section className="panel"><div className="panel-heading"><p className="eyebrow">Available through SimpleFIN</p><h2>Choose accounts to link</h2><p>SimpleFIN does not consistently report account type, so confirm whether each account is checking, savings, credit card, or another asset.</p></div><div className="discovered-accounts">{accounts.map(account => <label className={`discovered-account ${account.linked ? 'linked' : ''}`} key={account.external_id}><input type="checkbox" disabled={account.linked} checked={account.linked || Boolean(selected[account.external_id])} onChange={event => setSelected(current => ({ ...current, [account.external_id]: event.target.checked }))} /><span><strong>{account.name}</strong><small>{account.institution} · As of {account.balance_date}</small></span><strong>{money.format(account.balance)}</strong><select aria-label={`Account type for ${account.name}`} disabled={account.linked} value={accountTypes[account.external_id] ?? 'checking'} onChange={event => setAccountTypes(current => ({ ...current, [account.external_id]: event.target.value }))}><option value="checking">Checking</option><option value="savings">Savings</option><option value="credit_card">Credit card</option><option value="other">Other asset</option></select>{account.linked && <em>Linked</em>}</label>)}</div><button className="button primary" disabled={syncing || !accounts.some(account => selected[account.external_id] && !account.linked)} onClick={() => void link()}><Link2 size={17} /> Link selected accounts</button></section>}</div>;
}

function AccountModal({ onClose, onCreated }: { onClose: () => void; onCreated: (message: string) => Promise<void> }) {
  type AddMethod = 'choose' | 'manual' | 'upload' | 'link';
  const [method, setMethod] = useState<AddMethod>('choose');
  const [name, setName] = useState('');
  const [institution, setInstitution] = useState('');
  const [accountType, setAccountType] = useState('taxable_brokerage');
  const [kind, setKind] = useState<'asset' | 'liability'>('asset');
  const [tax, setTax] = useState('taxable');
  const [balance, setBalance] = useState('');
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [provider, setProvider] = useState('fidelity');
  const [file, setFile] = useState<File | null>(null);
  const [simpleFinStatus, setSimpleFinStatus] = useState<SimpleFinStatus | null>(null);
  const [simpleFinToken, setSimpleFinToken] = useState('');
  const [remoteAccounts, setRemoteAccounts] = useState<SimpleFinAccount[]>([]);
  const [selectedRemote, setSelectedRemote] = useState<Record<string, boolean>>({});
  const [remoteTypes, setRemoteTypes] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);

  const fail = (error: unknown) => setModalError(error instanceof Error ? error.message : String(error));
  const typeChanged = (type: string) => {
    setAccountType(type);
    const liability = ['credit_card', 'mortgage', 'loan'].includes(type);
    setKind(liability ? 'liability' : 'asset');
    setTax(type === 'roth_ira' ? 'tax_free' : ['traditional_ira', '401k'].includes(type) ? 'tax_deferred' : 'taxable');
  };
  const chooseMethod = (next: AddMethod) => {
    setModalError(null); setMethod(next);
    if (next === 'upload') {
      setProvider('fidelity'); setName('Fidelity Brokerage'); setInstitution('Fidelity');
      setAccountType('taxable_brokerage'); setKind('asset'); setTax('taxable'); setFile(null);
    }
    if (next === 'manual') {
      setName(''); setInstitution(''); setAccountType('taxable_brokerage');
      setKind('asset'); setTax('taxable'); setBalance('');
    }
  };
  const providerChanged = (next: string) => {
    const labels: Record<string, string> = { fidelity: 'Fidelity', robinhood: 'Robinhood', schwab: 'Charles Schwab' };
    setProvider(next); setInstitution(labels[next]); setFile(null);
    if (!name || /^(Fidelity|Robinhood|Charles Schwab) Brokerage$/.test(name)) setName(`${labels[next]} Brokerage`);
  };
  const manualSubmit = async (event: FormEvent) => {
    event.preventDefault(); setSaving(true); setModalError(null);
    try {
      const account = await api.post<Account>('/api/accounts', { name, institution, account_type: accountType, account_kind: kind, tax_treatment: tax, currency: 'USD' });
      if (balance) await api.post(`/api/accounts/${account.id}/snapshots`, { date, value: Math.abs(Number(balance)), source: 'manual' });
      await onCreated(`${name} added.`);
    } catch (error) { fail(error); } finally { setSaving(false); }
  };
  const uploadSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!file) { setModalError('Choose a statement to upload.'); return; }
    setSaving(true); setModalError(null);
    const body = new FormData();
    body.set('name', name); body.set('institution', institution); body.set('account_type', accountType); body.set('tax_treatment', tax); body.set('provider', provider); body.set('statement_date', date); body.set('statement', file);
    try {
      const result = await api.upload<{ import: { position_count: number; total_value: number; statement_date: string } }>('/api/accounts/from-statement', body);
      await onCreated(`${name} added with ${result.import.position_count} positions totaling ${money.format(result.import.total_value)} as of ${result.import.statement_date}.`);
    } catch (error) { fail(error); } finally { setSaving(false); }
  };
  const setDiscovered = (accounts: SimpleFinAccount[]) => {
    setRemoteAccounts(accounts);
    setSelectedRemote(Object.fromEntries(accounts.map(account => [account.external_id, !account.linked])));
    setRemoteTypes(Object.fromEntries(accounts.map(account => [account.external_id, /credit|card/i.test(account.name) ? 'credit_card' : 'checking'])));
  };
  const loadSimpleFin = useCallback(async () => {
    setSaving(true); setModalError(null);
    try {
      const status = await api.get<SimpleFinStatus>('/api/connections/simplefin/status'); setSimpleFinStatus(status);
      if (status.configured) setDiscovered(await api.get<SimpleFinAccount[]>('/api/connections/simplefin/accounts'));
    } catch (error) { fail(error); } finally { setSaving(false); }
  }, []);
  useEffect(() => { if (method === 'link' && simpleFinStatus === null) void loadSimpleFin(); }, [loadSimpleFin, method, simpleFinStatus]);
  const setupSimpleFin = async (event: FormEvent) => {
    event.preventDefault(); setSaving(true); setModalError(null);
    try {
      const result = await api.post<{ status: SimpleFinStatus; accounts: SimpleFinAccount[] }>('/api/connections/simplefin/setup', { setup_token: simpleFinToken });
      setSimpleFinStatus(result.status); setSimpleFinToken(''); setDiscovered(result.accounts);
    } catch (error) { fail(error); } finally { setSaving(false); }
  };
  const linkSimpleFin = async () => {
    const chosen = remoteAccounts.filter(account => selectedRemote[account.external_id] && !account.linked);
    if (!chosen.length) { setModalError('Select at least one account to link.'); return; }
    setSaving(true); setModalError(null);
    try {
      const result = await api.post<{ accounts_linked: number }>('/api/connections/simplefin/link', { accounts: chosen.map(account => ({ external_id: account.external_id, account_type: remoteTypes[account.external_id] ?? 'checking' })) });
      await onCreated(`Linked ${result.accounts_linked} bank or card account${result.accounts_linked === 1 ? '' : 's'} through SimpleFIN.`);
    } catch (error) { fail(error); } finally { setSaving(false); }
  };

  const title = method === 'choose' ? 'Add an account' : method === 'manual' ? 'Enter it manually' : method === 'upload' ? 'Upload a statement' : 'Link a bank or card';
  const description = method === 'choose' ? 'Choose how you want to bring this account into Local Finance.' : method === 'manual' ? 'Add a current balance now and update it whenever you like.' : method === 'upload' ? 'Create the investment account and import its first statement together.' : 'Connect directly through SimpleFIN and choose the accounts you want to track.';
  return <div className="modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}><section className="modal account-modal"><button className="modal-close" onClick={onClose} aria-label="Close"><X /></button>{method !== 'choose' && <button className="modal-back" onClick={() => chooseMethod('choose')} aria-label="Back to account methods"><ArrowLeft size={16} /></button>}<div className="panel-heading"><p className="eyebrow">Build your balance sheet</p><h2>{title}</h2><p>{description}</p></div>{modalError && <div className="inline-error">{modalError}</div>}{method === 'choose' && <div className="add-methods"><button onClick={() => chooseMethod('upload')}><span><FileUp /></span><strong>Upload a statement</strong><small>Robinhood PDF or Fidelity and Schwab CSV</small><ChevronRight /></button><button onClick={() => chooseMethod('link')}><span><Link2 /></span><strong>Link bank or card</strong><small>Connect North American accounts through SimpleFIN</small><ChevronRight /></button><button onClick={() => chooseMethod('manual')}><span><Plus /></span><strong>Enter manually</strong><small>Investments, property, loans, and custom balances</small><ChevronRight /></button></div>}{method === 'manual' && <form onSubmit={manualSubmit} className="modal-form"><label>Account name<input required value={name} onChange={event => setName(event.target.value)} placeholder="Fidelity Roth IRA" autoFocus /></label><label>Institution<input value={institution} onChange={event => setInstitution(event.target.value)} placeholder="Fidelity" /></label><label>Account type<AccountTypeSelect value={accountType} onChange={typeChanged} /></label><div className="two-columns"><label>Current balance<input type="number" min="0" step="0.01" value={balance} onChange={event => setBalance(event.target.value)} placeholder="0.00" /></label><label>As of<input type="date" value={date} onChange={event => setDate(event.target.value)} /></label></div><button className="button primary full" disabled={saving}>{saving ? <RefreshCw className="spin" size={17} /> : <Plus size={17} />} Add account</button></form>}{method === 'upload' && <form onSubmit={uploadSubmit} className="modal-form"><div className="two-columns"><label>Brokerage<select value={provider} onChange={event => providerChanged(event.target.value)}><option value="fidelity">Fidelity CSV</option><option value="robinhood">Robinhood PDF</option><option value="schwab">Schwab CSV</option></select></label><label>Account type<select value={accountType} onChange={event => typeChanged(event.target.value)}><option value="taxable_brokerage">Taxable brokerage</option><option value="roth_ira">Roth IRA</option><option value="traditional_ira">Traditional IRA</option><option value="401k">401(k)</option></select></label></div><label>Account name<input required value={name} onChange={event => setName(event.target.value)} /></label><label>Institution<input value={institution} onChange={event => setInstitution(event.target.value)} /></label><StatementDateField provider={provider} value={date} onChange={setDate} /><StatementFileDrop provider={provider} file={file} onFile={nextFile => { setModalError(null); setFile(nextFile); }} onRejected={message => { setFile(null); setModalError(message); }} modal /><button className="button primary full" disabled={saving || !file}>{saving ? <RefreshCw className="spin" size={17} /> : <FileUp size={17} />} Add account and import</button></form>}{method === 'link' && <div className="modal-form bank-onboarding">{saving && simpleFinStatus === null ? <div className="loading"><RefreshCw className="spin" /> Checking SimpleFIN…</div> : !simpleFinStatus?.configured ? <form className="connection-form" onSubmit={setupSimpleFin}><label>One-time setup token<input type="password" autoComplete="off" value={simpleFinToken} onChange={event => setSimpleFinToken(event.target.value)} placeholder="Paste the token from SimpleFIN Bridge" /></label><button className="button primary full" disabled={saving || !simpleFinToken.trim()}>{saving ? <RefreshCw className="spin" size={17} /> : <Link2 size={17} />} Connect SimpleFIN</button><a href="https://bridge.simplefin.org/" target="_blank" rel="noreferrer">Get a setup token from SimpleFIN Bridge</a></form> : <><div className="connection-status connected"><i />{simpleFinStatus.message}</div>{remoteAccounts.length ? <><div className="discovered-accounts compact">{remoteAccounts.map(account => <label className={`discovered-account ${account.linked ? 'linked' : ''}`} key={account.external_id}><input type="checkbox" disabled={account.linked} checked={account.linked || Boolean(selectedRemote[account.external_id])} onChange={event => setSelectedRemote(current => ({ ...current, [account.external_id]: event.target.checked }))} /><span><strong>{account.name}</strong><small>{account.institution} · {money.format(account.balance)}</small></span><select aria-label={`Account type for ${account.name}`} disabled={account.linked} value={remoteTypes[account.external_id] ?? 'checking'} onChange={event => setRemoteTypes(current => ({ ...current, [account.external_id]: event.target.value }))}><option value="checking">Checking</option><option value="savings">Savings</option><option value="credit_card">Credit card</option><option value="other">Other asset</option></select>{account.linked && <em>Linked</em>}</label>)}</div><button className="button primary full" disabled={saving || !remoteAccounts.some(account => selectedRemote[account.external_id] && !account.linked)} onClick={() => void linkSimpleFin()}><Link2 size={17} /> Link selected accounts</button></> : <EmptyState title="No accounts found" description="Add an institution in SimpleFIN Bridge, then return here to discover it." />}</>}</div>}</section></div>;
}

function AccountTypeSelect({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return <select value={value} onChange={event => onChange(event.target.value)}><option value="taxable_brokerage">Taxable brokerage</option><option value="roth_ira">Roth IRA</option><option value="traditional_ira">Traditional IRA</option><option value="401k">401(k)</option><option value="checking">Checking</option><option value="savings">Savings</option><option value="credit_card">Credit card</option><option value="mortgage">Mortgage</option><option value="loan">Loan</option><option value="property">Property</option><option value="other">Other</option></select>;
}

export default App;
