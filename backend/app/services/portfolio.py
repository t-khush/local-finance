from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from ..config import settings
from ..db import connect, transaction
from ..money import from_micros, from_minor, to_micros, to_minor
from ..parsers import (
    ParsedStatement,
    parse_fidelity_csv,
    parse_robinhood_pdf,
    parse_schwab_csv,
)
from ..parsers.common import StatementParseError, infer_date_from_filename
from ..schemas import AccountCreate, AccountUpdate, SnapshotCreate
from .quotes import fetch_quotes, is_cusip, quote_date


def now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


def _safe_filename(filename: str) -> str:
    name = Path(filename).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")
    return cleaned[:160] or "statement"


def create_account(payload: AccountCreate) -> dict:
    account_id = new_id()
    with transaction() as connection:
        connection.execute(
            """INSERT INTO accounts
            (id, name, institution, account_type, account_kind, tax_treatment,
             currency, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'manual', ?)""",
            (
                account_id,
                payload.name.strip(),
                payload.institution.strip(),
                payload.account_type,
                payload.account_kind,
                payload.tax_treatment,
                payload.currency.upper(),
                now_iso(),
            ),
        )
    return get_account(account_id)


def get_account(account_id: str) -> dict:
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
    if row is None:
        raise KeyError("Account not found")
    return _account_dict(row)


def _account_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "institution": row["institution"],
        "account_type": row["account_type"],
        "account_kind": row["account_kind"],
        "tax_treatment": row["tax_treatment"],
        "currency": row["currency"],
        "source": row["source"],
        "external_id": row["external_id"],
        "active": bool(row["active"]),
    }


def list_accounts() -> list[dict]:
    with connect() as connection:
        rows = connection.execute(
            """SELECT account.*,
                (SELECT value_minor FROM account_snapshots snapshot
                 WHERE snapshot.account_id = account.id
                 ORDER BY snapshot.snapshot_date DESC, snapshot.recorded_at DESC
                 LIMIT 1) AS latest_value_minor,
                (SELECT snapshot_date FROM account_snapshots snapshot
                 WHERE snapshot.account_id = account.id
                 ORDER BY snapshot.snapshot_date DESC, snapshot.recorded_at DESC
                 LIMIT 1) AS latest_date
               FROM accounts account
               WHERE account.active = 1
               ORDER BY account.account_kind, account.name"""
        ).fetchall()
    accounts = []
    for row in rows:
        account = _account_dict(row)
        raw_value = row["latest_value_minor"]
        account["balance"] = from_minor(raw_value) if raw_value is not None else 0
        account["net_worth_value"] = (
            -abs(account["balance"])
            if account["account_kind"] == "liability"
            else account["balance"]
        )
        account["as_of_date"] = row["latest_date"]
        accounts.append(account)
    return accounts


def update_account(account_id: str, payload: AccountUpdate) -> dict:
    get_account(account_id)
    balance_date = payload.balance_date
    if payload.balance is not None:
        if not balance_date:
            raise ValueError("Choose an as-of date when updating the balance.")
        try:
            date.fromisoformat(balance_date)
        except ValueError as error:
            raise ValueError("Balance date must use YYYY-MM-DD.") from error

    timestamp = now_iso()
    with transaction() as connection:
        connection.execute(
            """UPDATE accounts SET
                 name = ?, institution = ?, account_type = ?, account_kind = ?,
                 tax_treatment = ?, currency = ?, monthly_reset = 0
               WHERE id = ?""",
            (
                payload.name.strip(),
                payload.institution.strip(),
                payload.account_type,
                payload.account_kind,
                payload.tax_treatment,
                payload.currency.upper(),
                account_id,
            ),
        )
        if payload.balance is not None and balance_date is not None:
            connection.execute(
                """INSERT INTO account_snapshots
                   (id, account_id, snapshot_date, value_minor, source, recorded_at)
                   VALUES (?, ?, ?, ?, 'manual', ?)
                   ON CONFLICT(account_id, snapshot_date, source) DO UPDATE SET
                     value_minor = excluded.value_minor,
                     recorded_at = excluded.recorded_at""",
                (
                    new_id(),
                    account_id,
                    balance_date,
                    to_minor(Decimal(str(payload.balance))),
                    timestamp,
                ),
            )
    return get_account(account_id)


def delete_account(account_id: str) -> dict:
    account = get_account(account_id)
    with connect() as connection:
        stored_paths = [
            Path(row["stored_file_path"])
            for row in connection.execute(
                "SELECT stored_file_path FROM imports WHERE account_id = ?",
                (account_id,),
            ).fetchall()
        ]

    with transaction() as connection:
        connection.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        connection.execute(
            """DELETE FROM securities
               WHERE NOT EXISTS (
                 SELECT 1 FROM position_snapshots position
                 WHERE position.security_id = securities.id
               )"""
        )

    upload_root = settings.upload_dir.resolve()
    for stored_path in stored_paths:
        import_directory = stored_path.resolve().parent
        if import_directory != upload_root and upload_root in import_directory.parents:
            shutil.rmtree(import_directory, ignore_errors=True)
    return {"id": account_id, "name": account["name"], "deleted": True}


def add_manual_snapshot(account_id: str, payload: SnapshotCreate) -> dict:
    get_account(account_id)
    try:
        date.fromisoformat(payload.date)
    except ValueError as error:
        raise ValueError("Snapshot date must use YYYY-MM-DD.") from error
    with transaction() as connection:
        connection.execute(
            """INSERT INTO account_snapshots
               (id, account_id, snapshot_date, value_minor, source, recorded_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(account_id, snapshot_date, source) DO UPDATE SET
                 value_minor = excluded.value_minor,
                 recorded_at = excluded.recorded_at""",
            (
                new_id(),
                account_id,
                payload.date,
                to_minor(Decimal(str(payload.value))),
                payload.source,
                now_iso(),
            ),
        )
    return {"account_id": account_id, "date": payload.date, "value": payload.value}


def _parse_statement(
    provider: str,
    filename: str,
    raw: bytes,
    requested_date: str | None,
) -> ParsedStatement:
    fallback_date = requested_date or infer_date_from_filename(filename)
    if provider == "robinhood":
        return parse_robinhood_pdf(raw)
    if not fallback_date:
        raise StatementParseError(
            "Choose the statement date; it could not be inferred from the filename."
        )
    try:
        date.fromisoformat(fallback_date)
    except ValueError as error:
        raise StatementParseError("Statement date must use YYYY-MM-DD.") from error
    text = raw.decode("utf-8-sig")
    if provider == "fidelity":
        return parse_fidelity_csv(text, fallback_date)
    if provider == "schwab":
        return parse_schwab_csv(text, fallback_date)
    raise StatementParseError(f"Unsupported brokerage provider: {provider}")


def import_statement(
    account_id: str,
    provider: str,
    filename: str,
    raw: bytes,
    requested_date: str | None,
    parsed_statement: ParsedStatement | None = None,
) -> dict:
    account = get_account(account_id)
    if account["account_kind"] != "asset":
        raise ValueError(
            "Brokerage statements can only be imported into asset accounts."
        )
    if len(raw) > 30 * 1024 * 1024:
        raise ValueError("Statements must be 30 MB or smaller.")
    parsed = parsed_statement or _parse_statement(
        provider, filename, raw, requested_date
    )
    file_hash = hashlib.sha256(raw).hexdigest()
    imported_at = now_iso()
    import_id = new_id()
    safe_name = _safe_filename(filename)
    import_dir = settings.upload_dir / parsed.statement_date / import_id
    import_dir.mkdir(parents=True, exist_ok=False)
    stored_path = import_dir / safe_name
    stored_path.write_bytes(raw)
    text_path: Path | None = None
    if parsed.extracted_text is not None:
        text_path = import_dir / f"{Path(safe_name).stem}-extracted.txt"
        text_path.write_text(parsed.extracted_text, encoding="utf-8")

    try:
        with transaction() as connection:
            duplicate = connection.execute(
                "SELECT id FROM imports WHERE account_id = ? AND file_hash = ?",
                (account_id, file_hash),
            ).fetchone()
            if duplicate:
                raise ValueError("This exact statement has already been imported.")
            connection.execute(
                """UPDATE imports SET active = 0
                   WHERE account_id = ? AND statement_date = ?""",
                (account_id, parsed.statement_date),
            )
            connection.execute(
                """INSERT INTO imports
                   (id, account_id, provider, statement_date, source_file_name,
                    stored_file_path, extracted_text_path, file_hash,
                    total_value_minor, imported_at, active)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
                (
                    import_id,
                    account_id,
                    provider,
                    parsed.statement_date,
                    filename,
                    str(stored_path),
                    str(text_path) if text_path else None,
                    file_hash,
                    to_minor(parsed.total_value),
                    imported_at,
                ),
            )
            for position in parsed.positions:
                security = connection.execute(
                    "SELECT id FROM securities WHERE symbol = ? AND currency = ?",
                    (position.symbol, position.currency),
                ).fetchone()
                security_id = security["id"] if security else new_id()
                if security:
                    connection.execute(
                        "UPDATE securities SET name = ?, asset_type = ? WHERE id = ?",
                        (position.name, position.asset_type, security_id),
                    )
                else:
                    connection.execute(
                        """INSERT INTO securities
                           (id, symbol, name, currency, asset_type, created_at)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (
                            security_id,
                            position.symbol,
                            position.name,
                            position.currency,
                            position.asset_type,
                            imported_at,
                        ),
                    )
                connection.execute(
                    """INSERT INTO position_snapshots
                       (id, import_id, account_id, security_id, quantity,
                        statement_price_micros, market_value_minor,
                        cost_basis_minor, asset_type)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        new_id(),
                        import_id,
                        account_id,
                        security_id,
                        str(position.quantity),
                        to_micros(position.price)
                        if position.price is not None
                        else None,
                        to_minor(position.market_value),
                        to_minor(position.cost_basis)
                        if position.cost_basis is not None
                        else None,
                        position.asset_type,
                    ),
                )
            connection.execute(
                """INSERT INTO account_snapshots
                   (id, account_id, snapshot_date, value_minor, source,
                    import_id, recorded_at)
                   VALUES (?, ?, ?, ?, 'statement', ?, ?)
                   ON CONFLICT(account_id, snapshot_date, source) DO UPDATE SET
                     value_minor = excluded.value_minor,
                     import_id = excluded.import_id,
                     recorded_at = excluded.recorded_at""",
                (
                    new_id(),
                    account_id,
                    parsed.statement_date,
                    to_minor(parsed.total_value),
                    import_id,
                    imported_at,
                ),
            )
    except Exception:
        # Keep the upload directory only when its corresponding audit record exists.
        for path in import_dir.iterdir():
            path.unlink(missing_ok=True)
        import_dir.rmdir()
        raise
    return {
        "id": import_id,
        "account_id": account_id,
        "provider": provider,
        "statement_date": parsed.statement_date,
        "position_count": len(parsed.positions),
        "total_value": float(parsed.total_value),
        "source_account_name": parsed.source_account_name,
        "saved_file": str(stored_path),
        "extracted_text_file": str(text_path) if text_path else None,
    }


def create_account_with_statement(
    payload: AccountCreate,
    provider: str,
    filename: str,
    raw: bytes,
    requested_date: str | None,
) -> dict:
    """Validate a statement before creating its destination account.

    If storage or database work fails after validation, the new account is
    removed so onboarding never leaves an empty partial account behind.
    """
    if payload.account_kind != "asset":
        raise ValueError("Brokerage statements require an asset account.")
    if len(raw) > 30 * 1024 * 1024:
        raise ValueError("Statements must be 30 MB or smaller.")
    parsed = _parse_statement(provider, filename, raw, requested_date)
    account = create_account(payload)
    try:
        imported = import_statement(
            account["id"],
            provider,
            filename,
            raw,
            requested_date,
            parsed,
        )
    except Exception:
        with transaction() as connection:
            connection.execute("DELETE FROM accounts WHERE id = ?", (account["id"],))
        raise
    return {"account": get_account(account["id"]), "import": imported}


def list_holdings(account_id: str | None = None) -> list[dict]:
    parameters: list[str] = []
    account_filter = ""
    if account_id:
        account_filter = "AND imported.account_id = ?"
        parameters.append(account_id)
    with connect() as connection:
        rows = connection.execute(
            f"""SELECT position.*, security.symbol, security.name,
                       security.currency, imported.statement_date,
                       account.name AS account_name,
                       (SELECT price_micros FROM security_prices price
                        WHERE price.security_id = security.id
                        ORDER BY price.price_date DESC, price.fetched_at DESC LIMIT 1)
                        AS quote_price_micros,
                       (SELECT price_date FROM security_prices price
                        WHERE price.security_id = security.id
                        ORDER BY price.price_date DESC, price.fetched_at DESC LIMIT 1)
                        AS quote_date
                FROM position_snapshots position
                JOIN imports imported ON imported.id = position.import_id
                JOIN securities security ON security.id = position.security_id
                JOIN accounts account ON account.id = position.account_id
                WHERE imported.active = 1 {account_filter}
                ORDER BY account.name, position.market_value_minor DESC""",
            parameters,
        ).fetchall()
    holdings = []
    for row in rows:
        quantity = Decimal(row["quantity"])
        quote_micros = row["quote_price_micros"]
        use_quote = (
            quote_micros is not None
            and row["asset_type"] == "security"
            and row["quote_date"] >= row["statement_date"]
        )
        current_value = (
            quantity * Decimal(quote_micros) / Decimal(1_000_000)
            if use_quote
            else Decimal(row["market_value_minor"]) / Decimal(100)
        )
        holdings.append(
            {
                "account_id": row["account_id"],
                "account_name": row["account_name"],
                "symbol": row["symbol"],
                "name": row["name"],
                "quantity": float(quantity),
                "statement_price": (
                    from_micros(row["statement_price_micros"])
                    if row["statement_price_micros"] is not None
                    else None
                ),
                "current_price": from_micros(quote_micros) if use_quote else None,
                "statement_value": from_minor(row["market_value_minor"]),
                "current_value": round(float(current_value), 2),
                "cost_basis": (
                    from_minor(row["cost_basis_minor"])
                    if row["cost_basis_minor"] is not None
                    else None
                ),
                "asset_type": row["asset_type"],
                "statement_date": row["statement_date"],
                "quote_date": row["quote_date"],
            }
        )
    return holdings


async def refresh_prices() -> dict:
    holdings = list_holdings()
    skipped_symbols = sorted(
        {
            holding["symbol"]
            for holding in holdings
            if holding["asset_type"] == "security" and is_cusip(holding["symbol"])
        }
    )
    symbols = sorted(
        {
            holding["symbol"]
            for holding in holdings
            if holding["asset_type"] == "security"
            and re.fullmatch(r"[A-Z0-9.^:=/-]{1,32}", holding["symbol"])
            and not is_cusip(holding["symbol"])
        }
    )
    quotes, errors = await fetch_quotes(symbols)
    fetched_at = now_iso()
    with transaction() as connection:
        for quote in quotes:
            security = connection.execute(
                "SELECT id FROM securities WHERE symbol = ?", (quote.symbol,)
            ).fetchone()
            if not security:
                continue
            connection.execute(
                """INSERT INTO security_prices
                   (id, security_id, price_date, price_micros, provider,
                    provider_timestamp, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(security_id, price_date, provider) DO UPDATE SET
                     price_micros = excluded.price_micros,
                     provider_timestamp = excluded.provider_timestamp,
                     fetched_at = excluded.fetched_at""",
                (
                    new_id(),
                    security["id"],
                    quote_date(quote.timestamp),
                    to_micros(quote.price),
                    quote.provider,
                    quote.timestamp,
                    fetched_at,
                ),
            )

    refreshed_holdings = list_holdings()
    holdings_by_account: dict[str, list[dict]] = {}
    for holding in refreshed_holdings:
        holdings_by_account.setdefault(holding["account_id"], []).append(holding)
    snapshot_date = max((quote_date(quote.timestamp) for quote in quotes), default=None)
    if snapshot_date:
        with transaction() as connection:
            for account_id, account_holdings in holdings_by_account.items():
                total = sum(
                    (
                        Decimal(str(holding["current_value"]))
                        for holding in account_holdings
                    ),
                    Decimal(0),
                )
                connection.execute(
                    """INSERT INTO account_snapshots
                       (id, account_id, snapshot_date, value_minor, source, recorded_at)
                       VALUES (?, ?, ?, ?, 'market', ?)
                       ON CONFLICT(account_id, snapshot_date, source) DO UPDATE SET
                         value_minor = excluded.value_minor,
                         recorded_at = excluded.recorded_at""",
                    (new_id(), account_id, snapshot_date, to_minor(total), fetched_at),
                )
    return {
        "provider": quotes[0].provider if quotes else settings.quote_provider,
        "updated_count": len(quotes),
        "errors": errors,
        "skipped_symbols": skipped_symbols,
        "snapshot_date": snapshot_date,
    }


def history(account_id: str | None = None) -> dict:
    accounts = [
        account
        for account in list_accounts()
        if not account_id or account["id"] == account_id
    ]
    account_ids = [account["id"] for account in accounts]
    if account_id and not account_ids:
        raise KeyError("Account not found")
    if not account_ids:
        return {"scope": "overall", "points": [], "account_count": 0}
    placeholders = ",".join("?" for _ in account_ids)
    with connect() as connection:
        rows = connection.execute(
            f"""SELECT account_id, snapshot_date, value_minor, source, recorded_at
                FROM account_snapshots
                WHERE account_id IN ({placeholders})
                ORDER BY snapshot_date, recorded_at""",
            account_ids,
        ).fetchall()
    if account_id:
        by_date: dict[str, sqlite3.Row] = {}
        for row in rows:
            by_date[row["snapshot_date"]] = row
        return {
            "scope": "account",
            "account_id": account_id,
            "account_name": accounts[0]["name"],
            "account_count": 1,
            "points": [
                {
                    "date": point_date,
                    "value": from_minor(row["value_minor"]),
                    "source": row["source"],
                    "complete": True,
                    "covered_accounts": 1,
                    "total_accounts": 1,
                }
                for point_date, row in sorted(by_date.items())
            ],
        }

    points_by_account: dict[str, dict[str, sqlite3.Row]] = {
        account["id"]: {} for account in accounts
    }
    all_dates: set[str] = set()
    for row in rows:
        points_by_account[row["account_id"]][row["snapshot_date"]] = row
        all_dates.add(row["snapshot_date"])
    latest: dict[str, sqlite3.Row] = {}
    points = []
    kinds = {account["id"]: account["account_kind"] for account in accounts}
    for point_date in sorted(all_dates):
        source = "statement"
        for current_account_id in account_ids:
            point = points_by_account[current_account_id].get(point_date)
            if point:
                latest[current_account_id] = point
                if point["source"] == "market":
                    source = "market"
        total_minor = sum(
            (
                -abs(row["value_minor"])
                if kinds[current_account_id] == "liability"
                else row["value_minor"]
            )
            for current_account_id, row in latest.items()
        )
        points.append(
            {
                "date": point_date,
                "value": from_minor(total_minor),
                "source": source,
                "complete": len(latest) == len(account_ids),
                "covered_accounts": len(latest),
                "total_accounts": len(account_ids),
            }
        )
    return {"scope": "overall", "account_count": len(accounts), "points": points}


def dashboard() -> dict:
    accounts = list_accounts()
    assets = sum(
        account["balance"] for account in accounts if account["account_kind"] == "asset"
    )
    liabilities = sum(
        abs(account["balance"])
        for account in accounts
        if account["account_kind"] == "liability"
    )
    investments = sum(
        account["balance"]
        for account in accounts
        if account["account_type"]
        in {"taxable_brokerage", "roth_ira", "traditional_ira", "401k"}
    )
    return {
        "net_worth": round(assets - liabilities, 2),
        "assets": round(assets, 2),
        "liabilities": round(liabilities, 2),
        "investments": round(investments, 2),
        "accounts": accounts,
        "history": history(),
    }


def list_imports() -> list[dict]:
    with connect() as connection:
        rows = connection.execute(
            """SELECT imported.*, account.name AS account_name
               FROM imports imported
               JOIN accounts account ON account.id = imported.account_id
               WHERE imported.active = 1
               ORDER BY imported.statement_date DESC, imported.imported_at DESC"""
        ).fetchall()
    return [
        {
            "id": row["id"],
            "account_id": row["account_id"],
            "account_name": row["account_name"],
            "provider": row["provider"],
            "statement_date": row["statement_date"],
            "source_file_name": row["source_file_name"],
            "total_value": from_minor(row["total_value_minor"]),
            "imported_at": row["imported_at"],
        }
        for row in rows
    ]


def save_scenario(name: str, parameters: dict) -> dict:
    scenario_id = new_id()
    timestamp = now_iso()
    with transaction() as connection:
        connection.execute(
            """INSERT INTO retirement_scenarios
               (id, name, parameters_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)""",
            (scenario_id, name, json.dumps(parameters), timestamp, timestamp),
        )
    return {"id": scenario_id, "name": name, "parameters": parameters}


def list_scenarios() -> list[dict]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT * FROM retirement_scenarios ORDER BY updated_at DESC"
        ).fetchall()
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "parameters": json.loads(row["parameters_json"]),
        }
        for row in rows
    ]
