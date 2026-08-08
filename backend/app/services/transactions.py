from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from ..db import transaction
from ..money import from_minor, to_minor
from ..schemas import ManualTransactionCreate, ManualTransactionUpdate

DEFAULT_CATEGORIES = [
    "Groceries",
    "Dining",
    "Housing",
    "Utilities",
    "Transportation",
    "Shopping",
    "Health",
    "Entertainment",
    "Travel",
    "Subscriptions",
    "Insurance",
    "Taxes",
    "Education",
    "Gifts",
    "Income",
    "Transfer",
    "Other",
]


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return datetime.now(tz=UTC).isoformat()


def _validate_date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("Transaction date must use YYYY-MM-DD.") from error
    if parsed > date.today():
        raise ValueError("Transaction date cannot be in the future.")
    return parsed


def create_manual_transaction(payload: ManualTransactionCreate) -> dict:
    transaction_date = _validate_date(payload.date)
    amount_minor = to_minor(Decimal(str(payload.amount)))
    if payload.direction == "expense":
        amount_minor = -amount_minor

    timestamp = _now()
    transaction_id = _id()
    with transaction() as connection:
        account = connection.execute(
            "SELECT id, name FROM accounts WHERE id = ? AND active = 1",
            (payload.account_id,),
        ).fetchone()
        if account is None:
            raise KeyError("Account not found")

        connection.execute(
            """INSERT INTO transactions
               (id, account_id, transaction_date, amount_minor, payee,
                group_name, notes, pending, source, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'manual', ?)""",
            (
                transaction_id,
                payload.account_id,
                transaction_date.isoformat(),
                amount_minor,
                payload.payee.strip(),
                payload.group.strip() or "Other",
                payload.notes.strip(),
                timestamp,
            ),
        )

    return {
        "id": transaction_id,
        "account_id": payload.account_id,
        "account_name": account["name"],
        "date": transaction_date.isoformat(),
        "amount": from_minor(amount_minor),
        "payee": payload.payee.strip(),
        "group": payload.group.strip() or "Other",
        "notes": payload.notes.strip(),
        "pending": False,
        "source": "manual",
    }


def update_manual_transaction(
    transaction_id: str, payload: ManualTransactionUpdate
) -> dict:
    with transaction() as connection:
        existing = connection.execute(
            """SELECT tx.*, account.name AS account_name
               FROM transactions tx
               JOIN accounts account ON account.id = tx.account_id
               WHERE tx.id = ?""",
            (transaction_id,),
        ).fetchone()
        if existing is None:
            raise KeyError("Transaction not found")
        if existing["source"] != "manual":
            raise ValueError("Only manually created transactions can be edited.")

        account_id = payload.account_id or existing["account_id"]
        account = connection.execute(
            "SELECT id, name FROM accounts WHERE id = ? AND active = 1",
            (account_id,),
        ).fetchone()
        if account is None:
            raise KeyError("Account not found")

        transaction_date = (
            _validate_date(payload.date).isoformat()
            if payload.date is not None
            else existing["transaction_date"]
        )
        current_direction = "expense" if existing["amount_minor"] < 0 else "income"
        direction = payload.direction or current_direction
        amount_minor = (
            to_minor(Decimal(str(payload.amount)))
            if payload.amount is not None
            else abs(existing["amount_minor"])
        )
        if direction == "expense":
            amount_minor = -amount_minor

        payee = (
            payload.payee.strip() if payload.payee is not None else existing["payee"]
        )
        group = (
            payload.group.strip() or "Other"
            if payload.group is not None
            else existing["group_name"]
        )
        notes = (
            payload.notes.strip() if payload.notes is not None else existing["notes"]
        )
        connection.execute(
            """UPDATE transactions SET
                 account_id = ?, transaction_date = ?, amount_minor = ?,
                 payee = ?, group_name = ?, notes = ?
               WHERE id = ?""",
            (
                account_id,
                transaction_date,
                amount_minor,
                payee,
                group,
                notes,
                transaction_id,
            ),
        )

    return {
        "id": transaction_id,
        "account_id": account_id,
        "account_name": account["name"],
        "date": transaction_date,
        "amount": from_minor(amount_minor),
        "payee": payee,
        "group": group,
        "notes": notes,
        "pending": False,
        "source": "manual",
    }


def delete_manual_transaction(transaction_id: str) -> dict:
    with transaction() as connection:
        existing = connection.execute(
            "SELECT source FROM transactions WHERE id = ?", (transaction_id,)
        ).fetchone()
        if existing is None:
            raise KeyError("Transaction not found")
        if existing["source"] != "manual":
            raise ValueError("Only manually created transactions can be deleted.")
        connection.execute("DELETE FROM transactions WHERE id = ?", (transaction_id,))
    return {"id": transaction_id, "deleted": True}
