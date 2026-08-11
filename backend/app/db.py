from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .config import settings

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    institution TEXT NOT NULL DEFAULT '',
    account_type TEXT NOT NULL,
    account_kind TEXT NOT NULL CHECK (account_kind IN ('asset', 'liability')),
    tax_treatment TEXT NOT NULL DEFAULT 'taxable',
    currency TEXT NOT NULL DEFAULT 'USD',
    source TEXT NOT NULL DEFAULT 'manual',
    external_id TEXT,
    monthly_reset INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE(source, external_id)
);

CREATE TABLE IF NOT EXISTS securities (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    name TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD',
    asset_type TEXT NOT NULL DEFAULT 'security',
    created_at TEXT NOT NULL,
    UNIQUE(symbol, currency)
);

CREATE TABLE IF NOT EXISTS imports (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    statement_date TEXT NOT NULL,
    source_file_name TEXT NOT NULL,
    stored_file_path TEXT NOT NULL,
    extracted_text_path TEXT,
    file_hash TEXT NOT NULL,
    total_value_minor INTEGER NOT NULL,
    imported_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    period_start_date TEXT,
    activity_count INTEGER NOT NULL DEFAULT 0,
    reconciliation_json TEXT,
    history_status TEXT NOT NULL DEFAULT 'pending'
);

CREATE TABLE IF NOT EXISTS position_snapshots (
    id TEXT PRIMARY KEY,
    import_id TEXT NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    security_id TEXT NOT NULL REFERENCES securities(id),
    quantity TEXT NOT NULL,
    statement_price_micros INTEGER,
    market_value_minor INTEGER NOT NULL,
    cost_basis_minor INTEGER,
    asset_type TEXT NOT NULL,
    UNIQUE(import_id, security_id)
);

CREATE TABLE IF NOT EXISTS account_snapshots (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    snapshot_date TEXT NOT NULL,
    value_minor INTEGER NOT NULL,
    source TEXT NOT NULL,
    import_id TEXT REFERENCES imports(id) ON DELETE SET NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE(account_id, snapshot_date, source)
);

CREATE TABLE IF NOT EXISTS security_prices (
    id TEXT PRIMARY KEY,
    security_id TEXT NOT NULL REFERENCES securities(id) ON DELETE CASCADE,
    price_date TEXT NOT NULL,
    price_micros INTEGER NOT NULL,
    provider TEXT NOT NULL,
    provider_timestamp INTEGER NOT NULL,
    fetched_at TEXT NOT NULL,
    UNIQUE(security_id, price_date, provider)
);

CREATE TABLE IF NOT EXISTS statement_activities (
    id TEXT PRIMARY KEY,
    import_id TEXT NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    activity_date TEXT NOT NULL,
    settlement_date TEXT,
    security_id TEXT REFERENCES securities(id),
    action TEXT NOT NULL,
    quantity_delta TEXT NOT NULL DEFAULT '0',
    cash_delta_minor INTEGER NOT NULL DEFAULT 0,
    price_micros INTEGER,
    asset_type TEXT NOT NULL DEFAULT 'security',
    description TEXT NOT NULL DEFAULT '',
    raw_text TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    external_id TEXT,
    transaction_date TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    payee TEXT NOT NULL DEFAULT '',
    group_name TEXT NOT NULL DEFAULT 'Uncategorized',
    notes TEXT NOT NULL DEFAULT '',
    pending INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL,
    UNIQUE(source, external_id)
);

CREATE TABLE IF NOT EXISTS provider_credentials (
    provider TEXT PRIMARY KEY,
    secret_value TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS retirement_scenarios (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    parameters_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_snapshots_account_date
ON account_snapshots(account_id, snapshot_date);
CREATE UNIQUE INDEX IF NOT EXISTS idx_active_import_account_date
ON imports(account_id, statement_date) WHERE active = 1;
CREATE INDEX IF NOT EXISTS idx_positions_account
ON position_snapshots(account_id, import_id);
CREATE INDEX IF NOT EXISTS idx_statement_activities_import_date
ON statement_activities(import_id, activity_date);
CREATE INDEX IF NOT EXISTS idx_transactions_date
ON transactions(transaction_date);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    database_path = path or settings.database_path
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def initialize(path: Path | None = None) -> None:
    with connect(path) as connection:
        connection.executescript(SCHEMA)
        account_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(accounts)").fetchall()
        }
        if "monthly_reset" not in account_columns:
            connection.execute(
                """ALTER TABLE accounts
                   ADD COLUMN monthly_reset INTEGER NOT NULL DEFAULT 0"""
            )
        import_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(imports)").fetchall()
        }
        import_migrations = {
            "period_start_date": "TEXT",
            "activity_count": "INTEGER NOT NULL DEFAULT 0",
            "reconciliation_json": "TEXT",
            "history_status": "TEXT NOT NULL DEFAULT 'pending'",
        }
        for column, definition in import_migrations.items():
            if column not in import_columns:
                connection.execute(
                    f"ALTER TABLE imports ADD COLUMN {column} {definition}"
                )
        # Transaction entries are a budgeting ledger, not account valuations.
        # Remove snapshots created by the previous coupled implementation so
        # source statements, provider syncs, and explicit balance updates are
        # authoritative again.
        connection.execute(
            """DELETE FROM account_snapshots
               WHERE source IN ('manual_transaction', 'monthly_reset')"""
        )
        connection.execute("UPDATE accounts SET monthly_reset = 0")


@contextmanager
def transaction(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    connection = connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
