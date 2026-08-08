"""Loopback-only client used by the Hermes Local Finance MCP server."""

from __future__ import annotations

import json
import os
from datetime import date
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

DEFAULT_BASE_URL = "http://127.0.0.1:8088"
REQUEST_TIMEOUT_SECONDS = 10
SPENDING_ACCOUNT_TYPES = {"checking", "savings", "credit_card", "other"}
CATEGORIES = {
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
    "Other",
}


def base_url() -> str:
    value = os.getenv("LOCAL_FINANCE_URL", DEFAULT_BASE_URL).rstrip("/")
    parsed = urlparse(value)
    loopback_hosts = {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme != "http" or parsed.hostname not in loopback_hosts:
        raise RuntimeError(
            "LOCAL_FINANCE_URL must use HTTP on the local loopback interface."
        )
    return value


def request_json(method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(
        f"{base_url()}{path}",
        data=body,
        method=method,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        try:
            parsed_detail = json.loads(detail).get("detail", detail)
        except json.JSONDecodeError:
            parsed_detail = detail
        raise RuntimeError(
            f"Local Finance rejected the request: {parsed_detail}"
        ) from error
    except URLError as error:
        raise RuntimeError(
            "Local Finance is unavailable on this host. "
            "Make sure its Docker container is running."
        ) from error


def spending_accounts() -> list[dict[str, Any]]:
    accounts = request_json("GET", "/api/accounts")
    return [
        account
        for account in accounts
        if account.get("active", True)
        and account.get("account_type") in SPENDING_ACCOUNT_TYPES
    ]


def resolve_account(account_name: str) -> dict[str, Any]:
    accounts = spending_accounts()
    requested = account_name.strip().casefold()
    if requested:
        matches = [
            account
            for account in accounts
            if account.get("name", "").casefold() == requested
        ]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            choices = (
                ", ".join(account.get("name", "") for account in accounts) or "none"
            )
            raise ValueError(
                f"No eligible spending account named '{account_name}'. "
                f"Choices: {choices}."
            )
        raise ValueError(f"More than one eligible account is named '{account_name}'.")

    if len(accounts) == 1:
        return accounts[0]
    choices = ", ".join(account.get("name", "") for account in accounts) or "none"
    raise ValueError(f"Choose a spending account. Available accounts: {choices}.")


def list_spending_accounts() -> dict[str, Any]:
    accounts = spending_accounts()
    return {
        "accounts": [
            {
                "name": account.get("name", ""),
                "institution": account.get("institution", ""),
                "type": account.get("account_type", ""),
            }
            for account in accounts
        ],
        "instruction": "Use the exact account name when calling add_expense.",
    }


def read_transactions(
    limit: int = 50,
    account_name: str = "",
    start_date: str = "",
    end_date: str = "",
    category: str = "",
    search: str = "",
) -> dict[str, Any]:
    if not 1 <= limit <= 200:
        raise ValueError("Limit must be between 1 and 200 transactions.")

    clean_start = start_date.strip()
    clean_end = end_date.strip()
    try:
        parsed_start = date.fromisoformat(clean_start) if clean_start else None
        parsed_end = date.fromisoformat(clean_end) if clean_end else None
    except ValueError as error:
        raise ValueError("Transaction dates must use YYYY-MM-DD.") from error
    if parsed_start and parsed_end and parsed_start > parsed_end:
        raise ValueError("Start date cannot be after end date.")

    account_filter = account_name.strip().casefold()
    category_filter = category.strip().casefold()
    search_filter = search.strip().casefold()
    raw_transactions = request_json("GET", "/api/transactions?limit=1000")
    matches: list[dict[str, Any]] = []

    for transaction in raw_transactions:
        transaction_date = date.fromisoformat(transaction["date"])
        if parsed_start and transaction_date < parsed_start:
            continue
        if parsed_end and transaction_date > parsed_end:
            continue
        if (
            account_filter
            and transaction.get("account_name", "").casefold() != account_filter
        ):
            continue
        if (
            category_filter
            and transaction.get("group", "").casefold() != category_filter
        ):
            continue
        searchable = " ".join(
            [transaction.get("payee", ""), transaction.get("notes", "")]
        ).casefold()
        if search_filter and search_filter not in searchable:
            continue
        matches.append(transaction)

    visible = matches[:limit]
    return {
        "transactions": [
            {
                "transaction_id": transaction["id"],
                "date": transaction["date"],
                "amount": abs(transaction["amount"]),
                "direction": "expense" if transaction["amount"] < 0 else "income",
                "payee": transaction.get("payee", ""),
                "category": transaction.get("group", "Uncategorized"),
                "notes": transaction.get("notes", ""),
                "pending": transaction.get("pending", False),
                "source": transaction.get("source", ""),
                "account": transaction.get("account_name", ""),
                "editable": transaction.get("source") == "manual",
            }
            for transaction in visible
        ],
        "returned": len(visible),
        "more_may_exist": len(matches) > limit or len(raw_transactions) == 1000,
        "read_only": True,
    }


def add_expense(
    amount: float,
    payee: str,
    account_name: str = "",
    category: str = "Other",
    transaction_date: str = "",
    notes: str = "",
) -> dict[str, Any]:
    if amount <= 0:
        raise ValueError("Expense amount must be greater than zero.")
    clean_payee = payee.strip()
    if not clean_payee:
        raise ValueError("A merchant or purchase description is required.")
    clean_category = category.strip().title()
    if clean_category not in CATEGORIES:
        choices = ", ".join(sorted(CATEGORIES))
        raise ValueError(f"Unknown category '{category}'. Choose one of: {choices}.")

    clean_date = transaction_date.strip() or date.today().isoformat()
    try:
        parsed_date = date.fromisoformat(clean_date)
    except ValueError as error:
        raise ValueError("Transaction date must use YYYY-MM-DD.") from error
    if parsed_date > date.today():
        raise ValueError("Transaction date cannot be in the future.")

    account = resolve_account(account_name)
    result = request_json(
        "POST",
        "/api/transactions",
        {
            "account_id": account["id"],
            "date": clean_date,
            "amount": amount,
            "direction": "expense",
            "payee": clean_payee,
            "group": clean_category,
            "notes": notes.strip(),
        },
    )
    return {
        "recorded": True,
        "transaction_id": result["id"],
        "date": result["date"],
        "amount": abs(result["amount"]),
        "payee": result["payee"],
        "category": result["group"],
        "account": result["account_name"],
        "financial_totals_changed": False,
    }


def edit_transaction(
    transaction_id: str,
    amount: float | None = None,
    payee: str | None = None,
    account_name: str | None = None,
    category: str | None = None,
    transaction_date: str | None = None,
    notes: str | None = None,
    direction: str | None = None,
) -> dict[str, Any]:
    clean_id = transaction_id.strip()
    if not clean_id:
        raise ValueError("A transaction ID from read_transactions is required.")

    payload: dict[str, Any] = {}
    if amount is not None:
        if amount <= 0:
            raise ValueError("Transaction amount must be greater than zero.")
        payload["amount"] = amount
    if payee is not None:
        payload["payee"] = payee.strip()
    if account_name is not None:
        clean_account = account_name.strip()
        if not clean_account:
            raise ValueError("Account name cannot be blank.")
        payload["account_id"] = resolve_account(clean_account)["id"]
    if category is not None:
        clean_category = category.strip().title()
        if clean_category not in CATEGORIES:
            choices = ", ".join(sorted(CATEGORIES))
            raise ValueError(
                f"Unknown category '{category}'. Choose one of: {choices}."
            )
        payload["group"] = clean_category
    if transaction_date is not None:
        clean_date = transaction_date.strip()
        try:
            parsed_date = date.fromisoformat(clean_date)
        except ValueError as error:
            raise ValueError("Transaction date must use YYYY-MM-DD.") from error
        if parsed_date > date.today():
            raise ValueError("Transaction date cannot be in the future.")
        payload["date"] = clean_date
    if notes is not None:
        payload["notes"] = notes.strip()
    if direction is not None:
        clean_direction = direction.strip().casefold()
        if clean_direction not in {"expense", "income"}:
            raise ValueError("Direction must be expense or income.")
        payload["direction"] = clean_direction
    if not payload:
        raise ValueError("Provide at least one transaction field to update.")

    result = request_json("PATCH", f"/api/transactions/{clean_id}", payload)
    return {
        "updated": True,
        "transaction_id": result["id"],
        "date": result["date"],
        "amount": abs(result["amount"]),
        "direction": "expense" if result["amount"] < 0 else "income",
        "payee": result["payee"],
        "category": result["group"],
        "notes": result["notes"],
        "account": result["account_name"],
        "financial_totals_changed": False,
    }


def delete_transaction(transaction_id: str, confirm: bool = False) -> dict[str, Any]:
    clean_id = transaction_id.strip()
    if not clean_id:
        raise ValueError("A transaction ID from read_transactions is required.")
    if not confirm:
        raise ValueError(
            "Deletion requires confirm=true after an explicit user request."
        )
    result = request_json("DELETE", f"/api/transactions/{clean_id}")
    return {
        "deleted": result["deleted"],
        "transaction_id": result["id"],
        "financial_totals_changed": False,
    }
