from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import uuid
from bisect import bisect_right
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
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
from .quotes import (
    fetch_benchmark_prices,
    fetch_historical_prices,
    fetch_quotes,
    is_cusip,
    quote_date,
)

INVESTMENT_ACCOUNT_TYPES = {
    "taxable_brokerage",
    "roth_ira",
    "traditional_ira",
    "401k",
}


def now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


def _safe_filename(filename: str) -> str:
    name = Path(filename).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")
    return cleaned[:160] or "statement"


def _upsert_security(
    connection: sqlite3.Connection,
    symbol: str,
    name: str,
    currency: str,
    asset_type: str,
    created_at: str,
    update_existing: bool = True,
) -> str:
    security = connection.execute(
        "SELECT id FROM securities WHERE symbol = ? AND currency = ?",
        (symbol, currency),
    ).fetchone()
    if security:
        security_id = security["id"]
        if update_existing:
            connection.execute(
                "UPDATE securities SET name = ?, asset_type = ? WHERE id = ?",
                (name, asset_type, security_id),
            )
        return security_id
    security_id = new_id()
    connection.execute(
        """INSERT INTO securities
           (id, symbol, name, currency, asset_type, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (security_id, symbol, name, currency, asset_type, created_at),
    )
    return security_id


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
                 LIMIT 1) AS latest_date,
                (SELECT snapshot_date FROM account_snapshots snapshot
                 WHERE snapshot.account_id = account.id
                   AND snapshot.source IN ('manual', 'statement', 'simplefin')
                 ORDER BY snapshot.snapshot_date DESC, snapshot.recorded_at DESC
                 LIMIT 1) AS latest_authoritative_date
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
        account["last_updated_date"] = row["latest_authoritative_date"]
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
    target_account: dict | None = None,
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
        return parse_fidelity_csv(
            text,
            fallback_date,
            target_account["name"] if target_account else None,
            target_account["account_type"] if target_account else None,
        )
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
        provider, filename, raw, requested_date, account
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
                    total_value_minor, imported_at, active, period_start_date,
                    activity_count, history_status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 'pending')""",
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
                    parsed.period_start_date,
                    len(parsed.activities),
                ),
            )
            for position in parsed.positions:
                security_id = _upsert_security(
                    connection,
                    position.symbol,
                    position.name,
                    position.currency,
                    position.asset_type,
                    imported_at,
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
            for activity in parsed.activities:
                security_id = None
                if activity.symbol:
                    security_id = _upsert_security(
                        connection,
                        activity.symbol,
                        activity.name or activity.symbol,
                        account["currency"],
                        activity.asset_type,
                        imported_at,
                        update_existing=False,
                    )
                connection.execute(
                    """INSERT INTO statement_activities
                       (id, import_id, account_id, activity_date, settlement_date,
                        security_id, action, quantity_delta, cash_delta_minor,
                        price_micros, asset_type, description, raw_text)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        new_id(),
                        import_id,
                        account_id,
                        activity.activity_date,
                        activity.settlement_date,
                        security_id,
                        activity.action,
                        str(activity.quantity_delta),
                        to_minor(activity.cash_delta),
                        to_micros(activity.price)
                        if activity.price is not None
                        else None,
                        activity.asset_type,
                        activity.name,
                        activity.raw_text,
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
    reconciliation = reconcile_import(import_id)
    return {
        "id": import_id,
        "account_id": account_id,
        "provider": provider,
        "statement_date": parsed.statement_date,
        "position_count": len(parsed.positions),
        "total_value": float(parsed.total_value),
        "source_account_name": parsed.source_account_name,
        "activity_count": len(parsed.activities),
        "reconciliation": reconciliation,
        "saved_file": str(stored_path),
        "extracted_text_file": str(text_path) if text_path else None,
    }


def _import_quantities(
    connection: sqlite3.Connection, import_id: str
) -> dict[str, Decimal]:
    rows = connection.execute(
        """SELECT security.symbol, position.quantity
           FROM position_snapshots position
           JOIN securities security ON security.id = position.security_id
           WHERE position.import_id = ?""",
        (import_id,),
    ).fetchall()
    return {row["symbol"]: Decimal(row["quantity"]) for row in rows}


def reconcile_import(import_id: str) -> dict:
    """Compare a statement anchor with the prior anchor plus stated activity."""
    with connect() as connection:
        imported = connection.execute(
            "SELECT * FROM imports WHERE id = ?", (import_id,)
        ).fetchone()
        if imported is None:
            raise KeyError("Import not found")
        previous = connection.execute(
            """SELECT * FROM imports
               WHERE account_id = ? AND active = 1 AND statement_date < ?
               ORDER BY statement_date DESC, imported_at DESC LIMIT 1""",
            (imported["account_id"], imported["statement_date"]),
        ).fetchone()
        if previous is None:
            result = {
                "status": "initial_anchor",
                "statement_authoritative": True,
                "previous_statement_date": None,
                "activity_count": imported["activity_count"],
                "difference_count": 0,
                "quantity_differences": [],
                "cash_difference": 0.0,
                "message": "Saved as the first authoritative statement anchor.",
            }
        else:
            computed = _import_quantities(connection, previous["id"])
            reported = _import_quantities(connection, import_id)
            activity_rows = connection.execute(
                """SELECT activity.*, security.symbol
                   FROM statement_activities activity
                   LEFT JOIN securities security
                     ON security.id = activity.security_id
                   WHERE activity.import_id = ?
                     AND activity.activity_date >= ?
                     AND activity.activity_date <= ?
                   ORDER BY activity.activity_date, activity.id""",
                (
                    import_id,
                    previous["statement_date"],
                    imported["statement_date"],
                ),
            ).fetchall()
            cash_delta = Decimal(0)
            for activity in activity_rows:
                cash_delta += Decimal(activity["cash_delta_minor"]) / Decimal(100)
                if activity["symbol"] and activity["quantity_delta"] != "0":
                    computed[activity["symbol"]] = computed.get(
                        activity["symbol"], Decimal(0)
                    ) + Decimal(activity["quantity_delta"])
            computed["CASH-USD"] = computed.get("CASH-USD", Decimal(0)) + cash_delta

            differences = []
            symbols = (set(computed) | set(reported)) - {"CASH-USD"}
            tolerance = Decimal("0.000001")
            for symbol in sorted(symbols):
                calculated = computed.get(symbol, Decimal(0))
                statement_quantity = reported.get(symbol, Decimal(0))
                delta = statement_quantity - calculated
                if abs(delta) > tolerance:
                    differences.append(
                        {
                            "symbol": symbol,
                            "calculated_quantity": float(calculated),
                            "statement_quantity": float(statement_quantity),
                            "adjustment": float(delta),
                        }
                    )
            cash_difference = reported.get("CASH-USD", Decimal(0)) - computed.get(
                "CASH-USD", Decimal(0)
            )
            cash_mismatch = abs(cash_difference) > Decimal("0.02")
            difference_count = len(differences) + int(cash_mismatch)
            if imported["provider"] in {"fidelity", "schwab"}:
                status = "anchor_only"
                message = (
                    "Saved as an authoritative CSV holdings anchor. Because this "
                    "export has no transaction history, changes since the prior CSV "
                    "are not assigned to specific dates."
                )
            elif difference_count:
                status = (
                    "anchor_only"
                    if not activity_rows
                    else "reconciled_with_adjustments"
                )
                message = (
                    "The imported activity did not fully explain the new statement. "
                    f"Local Finance used the statement's reported holdings and cash "
                    f"and adjusted {difference_count} difference"
                    f"{'s' if difference_count != 1 else ''}."
                )
            else:
                status = "reconciled"
                activity_word = "activity" if len(activity_rows) == 1 else "activities"
                message = (
                    f"Matched {len(activity_rows)} statement {activity_word} to the "
                    "reported holdings and cash. No differences found."
                )
            result = {
                "status": status,
                "statement_authoritative": True,
                "previous_statement_date": previous["statement_date"],
                "activity_count": len(activity_rows),
                "difference_count": difference_count,
                "quantity_differences": differences,
                "cash_difference": round(float(cash_difference), 2),
                "message": message,
            }
    with transaction() as connection:
        connection.execute(
            "UPDATE imports SET reconciliation_json = ? WHERE id = ?",
            (json.dumps(result), import_id),
        )
    return result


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
    parsed = _parse_statement(
        provider,
        filename,
        raw,
        requested_date,
        {"name": payload.name, "account_type": payload.account_type},
    )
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
                WHERE imported.active = 1
                  AND imported.id = (
                    SELECT latest.id
                    FROM imports latest
                    WHERE latest.account_id = imported.account_id
                      AND latest.active = 1
                    ORDER BY latest.statement_date DESC,
                             latest.imported_at DESC,
                             latest.id DESC
                    LIMIT 1
                  )
                  {account_filter}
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
                "import_id": row["import_id"],
                "statement_date": row["statement_date"],
                "quote_date": row["quote_date"],
            }
        )
    return holdings


def _anchor_state(connection: sqlite3.Connection, import_id: str) -> dict[str, dict]:
    rows = connection.execute(
        """SELECT position.*, security.symbol, security.name
           FROM position_snapshots position
           JOIN securities security ON security.id = position.security_id
           WHERE position.import_id = ?""",
        (import_id,),
    ).fetchall()
    state: dict[str, dict] = {}
    for row in rows:
        quantity = Decimal(row["quantity"])
        fallback_unit_value = Decimal(0)
        if quantity:
            fallback_unit_value = (
                Decimal(row["market_value_minor"]) / Decimal(100) / quantity
            )
        state[row["symbol"]] = {
            "security_id": row["security_id"],
            "name": row["name"],
            "quantity": quantity,
            "fallback_unit_value": fallback_unit_value,
            "asset_type": row["asset_type"],
        }
    return state


def _activity_rows(
    connection: sqlite3.Connection,
    import_id: str,
    start_exclusive: str,
    end_inclusive: str,
) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT activity.*, security.symbol, security.name
           FROM statement_activities activity
           LEFT JOIN securities security ON security.id = activity.security_id
           WHERE activity.import_id = ?
             AND activity.activity_date >= ?
             AND activity.activity_date <= ?
           ORDER BY activity.activity_date, activity.id""",
        (import_id, start_exclusive, end_inclusive),
    ).fetchall()


def _apply_activity(state: dict[str, dict], activity: sqlite3.Row) -> None:
    cash = state.setdefault(
        "CASH-USD",
        {
            "security_id": None,
            "name": "Brokerage Cash Balance",
            "quantity": Decimal(0),
            "fallback_unit_value": Decimal(1),
            "asset_type": "cash",
        },
    )
    cash["quantity"] += Decimal(activity["cash_delta_minor"]) / Decimal(100)
    symbol = activity["symbol"]
    if not symbol:
        return
    quantity_delta = Decimal(activity["quantity_delta"])
    if not quantity_delta:
        return
    position = state.setdefault(
        symbol,
        {
            "security_id": activity["security_id"],
            "name": activity["name"] or activity["description"] or symbol,
            "quantity": Decimal(0),
            "fallback_unit_value": Decimal(0),
            "asset_type": activity["asset_type"],
        },
    )
    position["quantity"] += quantity_delta
    if activity["price_micros"] is not None:
        unit_value = Decimal(activity["price_micros"]) / Decimal(1_000_000)
        if activity["asset_type"] == "option":
            unit_value *= Decimal(100)
        position["fallback_unit_value"] = unit_value


def _state_value(
    state: dict[str, dict],
    price_history: dict[str, list[tuple[str, Decimal]]],
    point_date: str,
) -> Decimal:
    total = Decimal(0)
    for symbol, position in state.items():
        quantity = position["quantity"]
        if not quantity:
            continue
        if position["asset_type"] == "cash" or symbol == "CASH-USD":
            total += quantity
            continue
        price = None
        if position["asset_type"] == "security":
            symbol_prices = price_history.get(symbol, [])
            price_index = bisect_right(symbol_prices, (point_date, Decimal("Infinity")))
            if price_index:
                price = symbol_prices[price_index - 1][1]
        total += quantity * (
            price if price is not None else position["fallback_unit_value"]
        )
    return total


def _weekdays(start_exclusive: str, end_exclusive: str) -> list[str]:
    current = date.fromisoformat(start_exclusive) + timedelta(days=1)
    end = date.fromisoformat(end_exclusive)
    values = []
    while current < end:
        if current.weekday() < 5:
            values.append(current.isoformat())
        current += timedelta(days=1)
    return values


async def rebuild_account_history(
    account_id: str, import_id: str | None = None
) -> dict:
    """Rebuild daily investment values from anchors, activity, and Yahoo closes."""
    account = get_account(account_id)
    if account["account_type"] not in {
        "taxable_brokerage",
        "roth_ira",
        "traditional_ira",
        "401k",
    }:
        return {"status": "not_investment_account", "point_count": 0, "errors": []}

    with connect() as connection:
        anchors = connection.execute(
            """SELECT * FROM imports
               WHERE account_id = ? AND active = 1
               ORDER BY statement_date, imported_at""",
            (account_id,),
        ).fetchall()
        if not anchors:
            return {"status": "no_statements", "point_count": 0, "errors": []}
        symbol_rows = connection.execute(
            """SELECT DISTINCT security.symbol
               FROM securities security
               LEFT JOIN position_snapshots position
                 ON position.security_id = security.id
               LEFT JOIN statement_activities activity
                 ON activity.security_id = security.id
               LEFT JOIN imports position_import
                 ON position_import.id = position.import_id
               LEFT JOIN imports activity_import
                 ON activity_import.id = activity.import_id
               WHERE security.asset_type = 'security'
                 AND ((position_import.account_id = ? AND position_import.active = 1)
                   OR (activity_import.account_id = ?
                       AND activity_import.active = 1))""",
            (account_id, account_id),
        ).fetchall()
    symbols = sorted(
        row["symbol"]
        for row in symbol_rows
        if re.fullmatch(r"[A-Z0-9.^:=/-]{1,32}", row["symbol"])
        and not is_cusip(row["symbol"])
    )
    first_date = anchors[0]["statement_date"]
    today = date.today().isoformat()
    historical_prices, errors = await fetch_historical_prices(
        symbols, first_date, today
    )
    fetched_at = now_iso()
    with transaction() as connection:
        for price in historical_prices:
            security = connection.execute(
                "SELECT id FROM securities WHERE symbol = ?", (price.symbol,)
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
                    price.price_date,
                    to_micros(price.price),
                    price.provider,
                    price.timestamp,
                    fetched_at,
                ),
            )
        connection.execute(
            """DELETE FROM account_snapshots
               WHERE account_id = ?
                 AND source IN (
                   'market', 'reconstructed', 'estimated', 'projected', 'provisional'
                 )""",
            (account_id,),
        )

    with connect() as connection:
        price_rows = connection.execute(
            """SELECT security.symbol, price.price_date, price.price_micros
               FROM security_prices price
               JOIN securities security ON security.id = price.security_id
               WHERE price.price_date >= ? AND price.price_date <= ?""",
            (first_date, today),
        ).fetchall()
        price_history: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
        for row in price_rows:
            price_history[row["symbol"]].append(
                (
                    row["price_date"],
                    Decimal(row["price_micros"]) / Decimal(1_000_000),
                )
            )
        for values in price_history.values():
            values.sort()
        priced_dates = [
            price_date
            for symbol, values in price_history.items()
            if symbol in symbols
            for price_date, _ in values
        ]
        latest_priced_date = max(priced_dates, default=None)

        snapshots: list[tuple[str, Decimal, str, str]] = []
        for index, anchor in enumerate(anchors):
            state = _anchor_state(connection, anchor["id"])
            next_anchor = anchors[index + 1] if index + 1 < len(anchors) else None
            if next_anchor:
                activities = _activity_rows(
                    connection,
                    next_anchor["id"],
                    anchor["statement_date"],
                    next_anchor["statement_date"],
                )
                by_date: dict[str, list[sqlite3.Row]] = defaultdict(list)
                for activity in activities:
                    if activity["activity_date"] <= anchor["statement_date"]:
                        _apply_activity(state, activity)
                    else:
                        by_date[activity["activity_date"]].append(activity)
                reconciliation = (
                    json.loads(next_anchor["reconciliation_json"])
                    if next_anchor["reconciliation_json"]
                    else None
                )
                if anchor["provider"] in {"fidelity", "schwab"}:
                    source = "projected"
                else:
                    source = (
                        "reconstructed"
                        if activities
                        and reconciliation
                        and reconciliation["status"] == "reconciled"
                        else "estimated"
                    )
                for point_date in _weekdays(
                    anchor["statement_date"], next_anchor["statement_date"]
                ):
                    for activity in by_date.get(point_date, []):
                        _apply_activity(state, activity)
                    snapshots.append(
                        (
                            point_date,
                            _state_value(state, price_history, point_date),
                            source,
                            anchor["id"],
                        )
                    )
            else:
                last_history_date = latest_priced_date if symbols else today
                if last_history_date is None:
                    continue
                for point_date in _weekdays(
                    anchor["statement_date"],
                    (
                        date.fromisoformat(last_history_date) + timedelta(days=1)
                    ).isoformat(),
                ):
                    source = (
                        "projected"
                        if anchor["provider"] in {"fidelity", "schwab"}
                        else "provisional"
                    )
                    snapshots.append(
                        (
                            point_date,
                            _state_value(state, price_history, point_date),
                            source,
                            anchor["id"],
                        )
                    )

    with transaction() as connection:
        for point_date, value, source, anchor_import_id in snapshots:
            connection.execute(
                """INSERT INTO account_snapshots
                   (id, account_id, snapshot_date, value_minor, source, import_id,
                    recorded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(account_id, snapshot_date, source) DO UPDATE SET
                     value_minor = excluded.value_minor,
                     import_id = excluded.import_id,
                     recorded_at = excluded.recorded_at""",
                (
                    new_id(),
                    account_id,
                    point_date,
                    to_minor(value),
                    source,
                    anchor_import_id,
                    fetched_at,
                ),
            )
        has_reconciliation_adjustments = any(
            anchor["provider"] == "robinhood"
            and anchor["reconciliation_json"]
            and json.loads(anchor["reconciliation_json"])["difference_count"]
            for anchor in anchors
        )
        status = "partial" if errors or has_reconciliation_adjustments else "ready"
        target_import_id = import_id or anchors[-1]["id"]
        connection.execute(
            "UPDATE imports SET history_status = ? WHERE id = ?",
            (status, target_import_id),
        )
    return {
        "status": status,
        "point_count": len(snapshots),
        "finalized_count": sum(
            source == "reconstructed" for _, _, source, _ in snapshots
        ),
        "projected_count": sum(source == "projected" for _, _, source, _ in snapshots),
        "provisional_count": sum(
            source == "provisional" for _, _, source, _ in snapshots
        ),
        "historical_price_count": len(historical_prices),
        "errors": errors,
    }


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
                if snapshot_date <= account_holdings[0]["statement_date"]:
                    continue
                anchor_import_id = account_holdings[0]["import_id"]
                anchor = connection.execute(
                    "SELECT provider FROM imports WHERE id = ?", (anchor_import_id,)
                ).fetchone()
                source = (
                    "projected"
                    if anchor and anchor["provider"] in {"fidelity", "schwab"}
                    else "provisional"
                )
                total = sum(
                    (
                        Decimal(str(holding["current_value"]))
                        for holding in account_holdings
                    ),
                    Decimal(0),
                )
                connection.execute(
                    """INSERT INTO account_snapshots
                       (id, account_id, snapshot_date, value_minor, source, import_id,
                        recorded_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(account_id, snapshot_date, source) DO UPDATE SET
                         value_minor = excluded.value_minor,
                         import_id = excluded.import_id,
                         recorded_at = excluded.recorded_at""",
                    (
                        new_id(),
                        account_id,
                        snapshot_date,
                        to_minor(total),
                        source,
                        anchor_import_id,
                        fetched_at,
                    ),
                )
    return {
        "provider": quotes[0].provider if quotes else settings.quote_provider,
        "updated_count": len(quotes),
        "errors": errors,
        "skipped_symbols": skipped_symbols,
        "snapshot_date": snapshot_date,
    }


def history(account_id: str | None = None, investment_only: bool = False) -> dict:
    accounts = [
        account
        for account in list_accounts()
        if (not account_id or account["id"] == account_id)
        and (not investment_only or account["account_type"] in INVESTMENT_ACCOUNT_TYPES)
    ]
    account_ids = [account["id"] for account in accounts]
    if account_id and not account_ids:
        raise KeyError("Account not found")
    if not account_ids:
        return {"scope": "overall", "points": [], "account_count": 0}
    placeholders = ",".join("?" for _ in account_ids)
    with connect() as connection:
        rows = connection.execute(
            f"""SELECT snapshot.account_id, snapshot.snapshot_date,
                       snapshot.value_minor, snapshot.source, snapshot.recorded_at,
                       imported.statement_date AS anchor_date,
                       imported.provider AS anchor_provider
                FROM account_snapshots snapshot
                LEFT JOIN imports imported ON imported.id = snapshot.import_id
                WHERE snapshot.account_id IN ({placeholders})
                ORDER BY snapshot.snapshot_date, snapshot.recorded_at""",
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
                    **(
                        {
                            "anchor_date": row["anchor_date"],
                            "anchor_provider": row["anchor_provider"],
                        }
                        if row["anchor_date"]
                        else {}
                    ),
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
    source_priority = {
        "statement": 0,
        "manual": 0,
        "simplefin": 0,
        "reconstructed": 1,
        "estimated": 2,
        "projected": 3,
        "market": 3,
        "provisional": 3,
    }
    for point_date in sorted(all_dates):
        source = "statement"
        for current_account_id in account_ids:
            point = points_by_account[current_account_id].get(point_date)
            if point:
                latest[current_account_id] = point
                if source_priority.get(point["source"], 0) > source_priority.get(
                    source, 0
                ):
                    source = point["source"]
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


async def benchmark_history(
    start_date: str, end_date: str, symbol: str = "SPY"
) -> dict:
    if symbol != "SPY":
        raise ValueError("SPY is the only supported benchmark.")
    try:
        date.fromisoformat(start_date)
        date.fromisoformat(end_date)
    except ValueError as error:
        raise ValueError("Benchmark dates must use YYYY-MM-DD.") from error
    prices = await fetch_benchmark_prices(symbol, start_date, end_date)
    return {
        "symbol": symbol,
        "provider": "yahoo",
        "price_type": "adjusted_close",
        "points": [
            {"date": price.price_date, "value": float(price.price)} for price in prices
        ],
    }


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
            "period_start_date": row["period_start_date"],
            "activity_count": row["activity_count"],
            "reconciliation": (
                json.loads(row["reconciliation_json"])
                if row["reconciliation_json"]
                else None
            ),
            "history_status": row["history_status"],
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
