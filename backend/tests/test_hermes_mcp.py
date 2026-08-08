from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

SCRIPT = (
    Path(__file__).parents[2] / "integrations" / "hermes" / "local_finance_client.py"
)
SPEC = importlib.util.spec_from_file_location("local_finance_client", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


ACCOUNTS = [
    {
        "id": "card-1",
        "name": "Demo Card",
        "institution": "Example Bank",
        "account_type": "credit_card",
        "active": True,
        "balance": 999.99,
    },
    {
        "id": "brokerage-1",
        "name": "Brokerage",
        "institution": "Example Brokerage",
        "account_type": "taxable_brokerage",
        "active": True,
        "balance": 100000,
    },
]


def test_list_spending_accounts_omits_balances_and_investments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        MODULE, "request_json", lambda method, path, payload=None: ACCOUNTS
    )

    result = MODULE.list_spending_accounts()

    assert result["accounts"] == [
        {"name": "Demo Card", "institution": "Example Bank", "type": "credit_card"}
    ]
    assert "balance" not in result["accounts"][0]


def test_add_expense_posts_only_a_ledger_expense(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_request(
        method: str, path: str, payload: dict[str, Any] | None = None
    ) -> Any:
        calls.append((method, path, payload))
        if path == "/api/accounts":
            return ACCOUNTS
        return {
            "id": "transaction-1",
            "account_name": "Demo Card",
            "date": "2026-08-07",
            "amount": -18.42,
            "payee": "Example Cafe",
            "group": "Dining",
        }

    monkeypatch.setattr(MODULE, "request_json", fake_request)
    result = MODULE.add_expense(
        amount=18.42,
        payee="Example Cafe",
        account_name="demo card",
        category="dining",
        transaction_date="2026-08-07",
        notes="Lunch",
    )

    assert calls[-1] == (
        "POST",
        "/api/transactions",
        {
            "account_id": "card-1",
            "date": "2026-08-07",
            "amount": 18.42,
            "direction": "expense",
            "payee": "Example Cafe",
            "group": "Dining",
            "notes": "Lunch",
        },
    )
    assert result["financial_totals_changed"] is False


def test_read_transactions_filters_and_returns_safe_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = [
        {
            "id": "secret-id",
            "account_id": "card-1",
            "account_name": "Demo Card",
            "date": "2026-08-07",
            "amount": -18.42,
            "payee": "Example Cafe",
            "group": "Dining",
            "notes": "Lunch with Sam",
            "pending": False,
            "source": "manual",
        },
        {
            "id": "other-id",
            "account_id": "checking-1",
            "account_name": "Checking",
            "date": "2026-07-01",
            "amount": 100,
            "payee": "Refund",
            "group": "Income",
            "notes": "",
            "pending": False,
            "source": "simplefin",
        },
    ]
    calls = []

    def fake_request(method: str, path: str, payload=None):
        calls.append((method, path, payload))
        return raw

    monkeypatch.setattr(MODULE, "request_json", fake_request)
    result = MODULE.read_transactions(
        account_name="demo card",
        start_date="2026-08-01",
        category="dining",
        search="sam",
    )

    assert calls == [("GET", "/api/transactions?limit=1000", None)]
    assert result == {
        "transactions": [
            {
                "transaction_id": "secret-id",
                "date": "2026-08-07",
                "amount": 18.42,
                "direction": "expense",
                "payee": "Example Cafe",
                "category": "Dining",
                "notes": "Lunch with Sam",
                "pending": False,
                "source": "manual",
                "account": "Demo Card",
                "editable": True,
            }
        ],
        "returned": 1,
        "more_may_exist": False,
        "read_only": True,
    }
    assert "account_id" not in result["transactions"][0]


def test_edit_transaction_patches_only_supplied_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    def fake_request(method: str, path: str, payload=None):
        calls.append((method, path, payload))
        return {
            "id": "transaction-1",
            "account_name": "Demo Card",
            "date": "2026-08-07",
            "amount": -24.57,
            "payee": "Example Restaurant",
            "group": "Dining",
            "notes": "Corrected",
        }

    monkeypatch.setattr(MODULE, "request_json", fake_request)
    result = MODULE.edit_transaction(
        transaction_id="transaction-1",
        amount=24.57,
        payee="Example Restaurant",
        category="dining",
        notes="Corrected",
    )

    assert calls == [
        (
            "PATCH",
            "/api/transactions/transaction-1",
            {
                "amount": 24.57,
                "payee": "Example Restaurant",
                "group": "Dining",
                "notes": "Corrected",
            },
        )
    ]
    assert result["updated"] is True
    assert result["financial_totals_changed"] is False


def test_delete_transaction_requires_confirmation_and_calls_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    def fake_request(method: str, path: str, payload=None):
        calls.append((method, path, payload))
        return {"id": "transaction-1", "deleted": True}

    monkeypatch.setattr(MODULE, "request_json", fake_request)
    with pytest.raises(ValueError, match="confirm=true"):
        MODULE.delete_transaction("transaction-1")

    result = MODULE.delete_transaction("transaction-1", confirm=True)

    assert calls == [("DELETE", "/api/transactions/transaction-1", None)]
    assert result == {
        "deleted": True,
        "transaction_id": "transaction-1",
        "financial_totals_changed": False,
    }


def test_read_transactions_rejects_an_inverted_date_range() -> None:
    with pytest.raises(ValueError, match="Start date"):
        MODULE.read_transactions(start_date="2026-08-07", end_date="2026-08-01")


def test_add_expense_refuses_an_ambiguous_missing_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = ACCOUNTS + [
        {
            "id": "checking-1",
            "name": "Checking",
            "institution": "Bank",
            "account_type": "checking",
            "active": True,
        }
    ]
    monkeypatch.setattr(
        MODULE, "request_json", lambda method, path, payload=None: accounts
    )

    with pytest.raises(ValueError, match="Choose a spending account"):
        MODULE.add_expense(amount=5, payee="Coffee")


def test_base_url_rejects_non_loopback_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_FINANCE_URL", "http://192.168.1.5:8088")

    with pytest.raises(RuntimeError, match="loopback"):
        MODULE.base_url()
