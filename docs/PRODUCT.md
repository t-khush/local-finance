# Product and architecture notes

## Product promise

Local Finance answers four questions clearly:

1. What is my net worth now?
2. How did it change overall and within each account?
3. What do I own, where is it held, and how fresh is each value?
4. What might my long-term plan look like under adjustable assumptions?

Budgeting is intentionally secondary. Transactions exist to provide spending
context and modeling inputs, not to reproduce envelope budgeting.

## Product principles

- **Never imply false precision.** Incomplete account coverage is visible and
  excluded from aggregate growth calculations.
- **Preserve source truth.** Statements, extracted text, statement prices, and
  market prices are separate records.
- **Account identity matters.** Institution, ownership, account type, and tax
  treatment are first-class—not encoded in filenames.
- **Local by default.** Sensitive uploads remain in the persistent data volume.
- **Adapters at external boundaries.** Broker parsers, quotes, and financial-data
  sources are replaceable.
- **Growth is not performance.** Balance change includes contributions until
  cash-flow-adjusted return calculations are implemented.

## Data flow

```text
Robinhood PDF ─┐
Fidelity CSV ──┼→ parser → import + positions → account snapshot ─┐
Schwab CSV ────┘                                                   │
                                                                  ├→ dashboard/history
Yahoo/Finnhub → quote adapter → daily security prices → snapshot ─┤
SimpleFIN → bank adapter → balances + transactions ───────────────┘
```

## Time-series semantics

An account point is complete when it represents that account's complete value
for a date. An overall point carries each account's latest known value forward,
but it is marked incomplete until every active account has at least one known
value. The UI does not calculate a percentage change across incomplete coverage.
In the overall view, partial points are omitted from the plotted line and
explained beside the chart; they remain available in the underlying history and
the relevant account-level view.

This solves the common failure where an early Robinhood-only statement appears
to be compared against a later total containing Robinhood, Fidelity, Schwab,
cash, and liabilities.

## Chart decision

Chart.js is used for the first release because the product needs conventional,
responsive line charts with good tooltips and efficient rendering. Its datasets
consume plain time-series objects, keeping the API independent of the rendering
library. D3 remains an option for later focus-and-context brushing, custom event
annotations, or unusually dense comparisons.

## Storage

SQLite stores normalized application data. Financial amounts are integer minor
units and security prices are integer millionths. Fractional quantities are
stored as decimal strings to avoid binary floating-point loss.

Uploads are kept under:

```text
data/uploads/YYYY-MM-DD/<import-id>/
```

Corrected same-date imports supersede the active database record without
deleting prior source files or audit rows.

## Deployment

Docker Compose runs one `app` service containing FastAPI, the compiled React UI,
scheduled jobs, SQLite, statement uploads, and direct provider clients. Provider
credentials never cross the backend/browser boundary and remain in the private
`local-finance_finance-data` volume.

## Bank connection decision

Local Finance owns the financial-data connection rather than depending on an
Actual Budget instance. The first adapter is SimpleFIN for North America. It
follows the reference workflow: claim a one-time setup token, store the returned
access URL locally, discover remote accounts, explicitly map account types, and
sync at most 90 days of balances and transactions.

SimpleFIN does not reliably expose whether an account is a credit card. Requiring
the user to confirm account type prevents a card balance from being counted as an
asset. Imported provider data and user-created transaction groups remain separate
so later syncs do not erase local organization.
