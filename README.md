# Local Finance

Local Finance is a private, self-hosted wealth dashboard centered on net worth,
investment positions, account-level growth, retirement planning, and directly
connected financial accounts. It is not a budgeting fork and does not require
an Actual Budget server.

## What works today

- Overall net worth, assets, liabilities, and investment totals
- Click-through account pages with account-level time-series charts and holdings
- Combined investment history with account-scoped time series and holdings
- Optional SPY growth comparison using Yahoo Finance adjusted closes
- Explicit incomplete-history warnings and comparable-growth safeguards
- Robinhood monthly statement PDF import
- Fidelity positions CSV import
- Charles Schwab positions CSV import
- Local retention of original uploads and Robinhood extracted text
- Daily Yahoo Finance price refreshes with a provider adapter boundary
- Account types for taxable brokerage, Roth IRA, traditional IRA, 401(k), bank
  accounts, credit cards, loans, mortgages, property, and custom assets
- Account editing, dated balance corrections, and confirmed account deletion
- Deterministic retirement projections with contributions, inflation,
  withdrawals, and Social Security/pension income
- Direct SimpleFIN bank and credit-card balances and transaction sync
- Fast manual expense, payment, and income entry with default categories
- Optional first-of-month resets for manually tracked liability accounts
- Lightweight local transaction grouping for manual and SimpleFIN entries
- Responsive Docker-hosted web UI

## Product tour

All accounts, balances, positions, transactions, and projections shown below
are fictional demo data.

![Local Finance overview with fictional data](docs/screenshots/overview.jpg)

[View the complete screenshot gallery](docs/screenshots/README.md), including
investments, account history, planning, transactions, import flows, and mobile.

## Quick start

Requirements: Docker Desktop and Docker Compose.

```bash
git clone https://github.com/t-khush/local-finance.git
cd local-finance
cp .env.example .env
docker compose up -d --build
```

Open [http://localhost:8088](http://localhost:8088).

The public template binds port `8088` to `127.0.0.1`. To reach the app from a
trusted LAN or tailnet, deliberately change `APP_BIND_ADDRESS` to `0.0.0.0` and
use appropriate firewall or Tailscale ACLs. Do not expose the application
directly to the public internet; there is no application-level login yet.

```bash
docker compose ps
docker compose logs -f app
docker compose down
```

Data is stored in the persistent Docker volume `local-finance_finance-data`.
This avoids macOS Desktop-folder permission prompts and survives container
rebuilds. Use the backup commands below to create a normal archive file.

## First-use workflow

The application starts empty; the repository and Docker image contain no sample
or personal holdings.

1. Select **Add account** and choose one of three paths:
   - **Upload a statement** to create an investment account from a Robinhood
     PDF or Fidelity/Schwab CSV.
   - **Link bank or card** to connect accounts directly through SimpleFIN.
   - **Enter manually** for property, loans, custom assets, or any balance you
     prefer to maintain yourself.
2. Add each brokerage or retirement account separately. Examples: Robinhood
   Brokerage, Fidelity Brokerage, Fidelity Roth IRA, Fidelity 401(k), and
   Schwab Brokerage.
3. Repeat statement imports monthly from **Investments**. Each statement becomes
   an exact, dated account value. Robinhood statements also rebuild the daily
   values between statements from confirmed activity and historical prices.
4. Open **Investments** for the combined time series, or select an account for
   its own history and current holdings. Toggle **Compare to SPY** for a
   normalized growth comparison.
5. Refresh prices to value the latest known holdings with end-of-day quotes.
6. Open **Transactions → Add transaction** to record a purchase, payment, or
   deposit for budgeting without changing account balances or net worth.

The account and its first statement are committed together. If a new statement
cannot be parsed or reconciled, Local Finance does not leave behind an empty
account or partial import.

The app deliberately calls percentage changes **balance growth**, not
investment returns. Deposits and withdrawals are not yet cash-flow-adjusted.

## Manual transactions

Manual transactions do not require SimpleFIN. Choose an account, enter an
amount and description, and select one of the built-in categories. Expenses
and payments remain in the budgeting ledger but never change assets,
liabilities, account history, or net worth. Those values come only from
statements, provider syncs, market refreshes, and explicit manual balance
updates, which prevents a later statement or sync from counting activity twice.

A local, transaction-only MCP integration lets a Hermes messaging agent search
the ledger and add, edit, or delete manual expenses without exposing balances
or opening another port. See the
[Hermes transaction tools](integrations/hermes/README.md) for capabilities and
setup.

Open any account from the Overview and choose **Edit account** to rename it,
change its institution or type, or record a corrected current balance. Balance
corrections create a new dated history point. The same dialog contains a
two-step permanent delete action; deletion also removes that account's local
transactions, snapshots, positions, and retained statement files.

## Brokerage behavior

### Robinhood

Upload the original selectable-text monthly-statement PDF. Local Finance:

1. Saves the PDF locally.
2. Extracts every page into a neighboring text file locally.
3. Parses the Portfolio Summary plus dated stock trades, option activity,
   dividends, and split allocations.
4. Replays statement activity from the prior statement using trade dates.
5. Downloads historical Yahoo closing prices to calculate daily account values.
6. Reconciles the calculated holdings and cash to the new statement. The
   statement always wins, and any differences are shown in the import result.

Dates after the latest statement are estimates: Local Finance holds the latest
confirmed quantities constant and applies each day's Yahoo closing prices. The
next statement confirms or revises those dates using the actual intervening
activity.

Image-only PDFs need local OCR before import.

### Fidelity

Single-account and combined Fidelity exports are supported. For a combined
export, Local Finance selects the source section matching the destination
account's name and type; you can upload the same file separately to Brokerage,
Roth IRA, and 401(k) destinations. Account numbers are used only transiently to
separate sections and are never stored as account metadata. Money-market rows
become `CASH-USD`. Options and negative positions are retained.

The Fidelity positions CSV is a dated holdings snapshot, not transaction
history. It provides an exact value on the export date and estimated daily
values afterward, but it cannot reconstruct quantity changes between exports.
That requires a future Fidelity statement or transaction-history parser.

Employer retirement plans sometimes export CUSIPs instead of public tickers.
Local Finance recognizes those identifiers, retains their statement values, and
skips them during quote refresh rather than reporting a false ticker failure.
A future mapping feature can attach publicly available fund proxies.

### Schwab

The parser handles Schwab's preamble, cash rows, market values, cost basis, and
Positions Total reconciliation. It reads the export's “as of” date when present.

Like Fidelity, the current Schwab positions CSV does not contain buys and sells.
Daily values after the export assume quantities remain unchanged; accurate
between-statement reconstruction requires a future statement or transaction
history parser.

## Direct bank and credit-card connection

Local Finance implements the same SimpleFIN Bridge protocol used by Actual for
North American institutions, but connects to SimpleFIN directly. No Actual
instance, sync ID, or Actual password is involved.

1. Create a SimpleFIN Bridge account and link your institutions.
2. In SimpleFIN, create a one-time setup token for Local Finance.
3. Open **Connections → SimpleFIN** and paste the token.
4. Review the discovered accounts. Because SimpleFIN does not consistently
   report account type, identify each as checking, savings, credit card, or
   another asset before linking it.
5. Use **Sync linked accounts** to retrieve balances and up to 90 days of
   available transactions.

The backend claims the token, validates the provider URL, and stores only the
resulting access credential in the private local SQLite database. The credential
is never returned to the browser. SimpleFIN is generally refreshed upstream
once daily, so this is intentionally not real-time data.

The bank integration has a provider boundary. SimpleFIN is the first implemented
adapter; Enable Banking, Akahu, and Pluggy are possible future regional adapters.

## Price providers

Yahoo Finance is the default and does not require a key:

```dotenv
QUOTE_PROVIDER=yahoo
```

The backend uses a provider interface, so quote storage and portfolio logic are
not coupled to Yahoo. Finnhub support is already available:

```dotenv
QUOTE_PROVIDER=finnhub
FINNHUB_API_KEY=your-key
```

Quotes are cached permanently as daily price observations. Robinhood imports
also request historical closes for between-statement reconstruction. Original
statement prices and values are never overwritten.

The Investments comparison downloads SPY adjusted closes from Yahoo for the
visible portfolio period. It compares percentage balance growth, not
cash-flow-adjusted investment returns, so deposits and withdrawals can affect
the Local Finance line.

## Development

Backend:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn backend.app.main:app --reload --port 8088
```

Frontend, in another terminal:

```bash
cd frontend
npm ci
npm run dev
```

Verification:

```bash
make test
make lint
docker compose build
```

## Privacy and backups

- Statements, extracted text, SQLite data, and bank-provider credentials are
  local and excluded from Git.
- Uploaded statement contents are not sent to an inference service.
- Security symbols are sent to the configured quote provider when refreshing
  prices.
- A SimpleFIN access credential is stored in plaintext in the local SQLite
  database, matching the security model of the reference self-hosted workflow.
- Back up the `local-finance_finance-data` volume and your `.env` separately.

Create a local backup archive:

```bash
docker run --rm \
  -v local-finance_finance-data:/data:ro \
  -v "$PWD":/backup \
  alpine tar czf /backup/local-finance-backup.tgz -C /data .
```

See [SECURITY.md](SECURITY.md) before allowing access beyond a trusted LAN or
tailnet.

## Roadmap

- Fidelity and Schwab statement/activity parsers, using sample statements to
  replace position-only CSV estimates with dated buys, sells, income, and cash
  movements
- Order-independent statement imports: allow missing months and late backfills,
  detect uncovered statement periods, then re-reconcile and rebuild every later
  anchor whenever an older statement is added
- Cash-flow-adjusted investment performance and contribution attribution
- Monte Carlo and historical-sequence retirement simulations
- Tax-aware account withdrawal ordering
- CUSIP-to-ticker mappings for workplace retirement plans
- Statement parser profiles and additional brokerages
- Real estate, mortgage amortization, and other manually valued assets
- Optional authentication and Tailscale-aware access controls
- Additional direct bank-data providers for regions outside North America
- Export, backup verification, and restore UI

## License

MIT. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
