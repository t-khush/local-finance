from datetime import date
from pathlib import Path

import pytest

from backend.app.config import settings
from backend.app.db import connect, initialize
from backend.app.schemas import (
    AccountCreate,
    AccountUpdate,
    ManualTransactionCreate,
    ManualTransactionUpdate,
    SnapshotCreate,
)
from backend.app.services.bank_connections import list_transactions
from backend.app.services.portfolio import (
    add_manual_snapshot,
    create_account,
    create_account_with_statement,
    dashboard,
    delete_account,
    get_account,
    history,
    import_statement,
    list_accounts,
    list_imports,
    update_account,
)
from backend.app.services.transactions import (
    create_manual_transaction,
    delete_manual_transaction,
    update_manual_transaction,
)


@pytest.fixture(autouse=True)
def isolated_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "database_path", tmp_path / "test.sqlite3")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    settings.upload_dir.mkdir()
    initialize()


def account(name: str) -> dict:
    return create_account(
        AccountCreate(
            name=name,
            institution="Test",
            account_type="taxable_brokerage",
        )
    )


def test_overall_history_marks_partial_account_coverage():
    robinhood = account("Robinhood")
    fidelity = account("Fidelity")
    add_manual_snapshot(
        robinhood["id"], SnapshotCreate(date="2026-06-30", value=35_302.68)
    )
    add_manual_snapshot(
        robinhood["id"], SnapshotCreate(date="2026-08-03", value=40_000)
    )
    add_manual_snapshot(
        fidelity["id"], SnapshotCreate(date="2026-08-03", value=100_000)
    )

    points = history()["points"]
    assert points[0] == {
        "date": "2026-06-30",
        "value": 35_302.68,
        "source": "statement",
        "complete": False,
        "covered_accounts": 1,
        "total_accounts": 2,
    }
    assert points[-1]["value"] == 140_000
    assert points[-1]["complete"] is True


def test_import_retains_original_file_and_replaces_same_date_snapshot():
    fidelity = account("Fidelity Brokerage")
    first = b"""Account number,Account name,Symbol,Description,Quantity,Last price,Current value,Type
REDACTED,Individual,VTI,Vanguard,1,$100,$100,Cash
"""
    result = import_statement(
        fidelity["id"], "fidelity", "positions.csv", first, "2026-08-03"
    )

    assert Path(result["saved_file"]).read_bytes() == first
    assert history(fidelity["id"])["points"][-1]["value"] == 100

    second = first.replace(b"$100,$100", b"$125,$125")
    import_statement(fidelity["id"], "fidelity", "corrected.csv", second, "2026-08-03")
    assert history(fidelity["id"])["points"][-1]["value"] == 125


def test_empty_transaction_list_is_a_valid_dashboard_state():
    assert list_transactions() == []


def test_manual_expense_is_ledger_only_and_preserves_asset_balance():
    checking = create_account(
        AccountCreate(
            name="Checking",
            institution="Test Bank",
            account_type="checking",
        )
    )
    today = date.today().isoformat()
    add_manual_snapshot(
        checking["id"], SnapshotCreate(date=today, value=100, source="manual")
    )

    create_manual_transaction(
        ManualTransactionCreate(
            account_id=checking["id"],
            date=today,
            amount=12.34,
            direction="expense",
            payee="Neighborhood market",
            group="Groceries",
        )
    )

    account_state = list_accounts()[0]
    assert account_state["balance"] == 100
    assert account_state["net_worth_value"] == 100
    assert history(checking["id"])["points"] == [
        {
            "date": today,
            "value": 100,
            "source": "manual",
            "complete": True,
            "covered_accounts": 1,
            "total_accounts": 1,
        }
    ]
    assert dashboard()["assets"] == 100
    assert dashboard()["liabilities"] == 0
    assert dashboard()["net_worth"] == 100
    assert list_transactions()[0]["group"] == "Groceries"


def test_manual_card_activity_preserves_statement_liability_balance():
    card = create_account(
        AccountCreate(
            name="Monthly card",
            account_type="credit_card",
            account_kind="liability",
        )
    )
    today = date.today().isoformat()
    add_manual_snapshot(
        card["id"], SnapshotCreate(date=today, value=999, source="manual")
    )

    create_manual_transaction(
        ManualTransactionCreate(
            account_id=card["id"],
            date=today,
            amount=50,
            direction="expense",
            payee="Purchase",
            group="Shopping",
        )
    )
    create_manual_transaction(
        ManualTransactionCreate(
            account_id=card["id"],
            date=today,
            amount=15,
            direction="income",
            payee="Card payment",
            group="Transfer",
        )
    )

    account_state = list_accounts()[0]
    assert account_state["balance"] == 999
    assert account_state["net_worth_value"] == -999
    assert dashboard()["assets"] == 0
    assert dashboard()["liabilities"] == 999
    assert dashboard()["net_worth"] == -999
    assert [item["amount"] for item in list_transactions()] == [15, -50]


def test_manual_transaction_edit_and_delete_are_ledger_only():
    card = create_account(
        AccountCreate(
            name="Demo card",
            institution="Example bank",
            account_type="credit_card",
            account_kind="liability",
        )
    )
    today = date.today().isoformat()
    add_manual_snapshot(card["id"], SnapshotCreate(date=today, value=500))
    created = create_manual_transaction(
        ManualTransactionCreate(
            account_id=card["id"],
            date=today,
            amount=12.34,
            payee="Example cafe",
            group="Dining",
        )
    )
    dashboard_before = dashboard()
    history_before = history(card["id"])

    updated = update_manual_transaction(
        created["id"],
        ManualTransactionUpdate(
            amount=15.67,
            payee="Example restaurant",
            group="Dining",
            notes="Corrected receipt",
        ),
    )

    assert updated["amount"] == -15.67
    assert updated["payee"] == "Example restaurant"
    assert updated["notes"] == "Corrected receipt"
    assert dashboard() == dashboard_before
    assert history(card["id"]) == history_before

    deleted = delete_manual_transaction(created["id"])
    assert deleted == {"id": created["id"], "deleted": True}
    assert list_transactions() == []
    assert dashboard() == dashboard_before
    assert history(card["id"]) == history_before


def test_synced_transactions_cannot_be_edited_or_deleted():
    checking = create_account(
        AccountCreate(
            name="Connected checking",
            institution="Example bank",
            account_type="checking",
        )
    )
    today = date.today().isoformat()
    with connect() as connection:
        connection.execute(
            """INSERT INTO transactions
               (id, account_id, external_id, transaction_date, amount_minor,
                payee, group_name, notes, pending, source, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, '', 0, 'simplefin', ?)""",
            (
                "synced-transaction",
                checking["id"],
                "provider-transaction",
                today,
                -1000,
                "Example merchant",
                "Shopping",
                f"{today}T12:00:00+00:00",
            ),
        )

    with pytest.raises(ValueError, match="manually created"):
        update_manual_transaction(
            "synced-transaction", ManualTransactionUpdate(group="Dining")
        )
    with pytest.raises(ValueError, match="manually created"):
        delete_manual_transaction("synced-transaction")
    assert len(list_transactions()) == 1


def test_initialize_removes_legacy_transaction_derived_snapshots():
    card = create_account(
        AccountCreate(
            name="Legacy card",
            account_type="credit_card",
            account_kind="liability",
        )
    )
    today = date.today().isoformat()
    add_manual_snapshot(
        card["id"], SnapshotCreate(date=today, value=200, source="manual")
    )
    add_manual_snapshot(
        card["id"], SnapshotCreate(date=today, value=80, source="manual_transaction")
    )
    with connect() as connection:
        connection.execute(
            "UPDATE accounts SET monthly_reset = 1 WHERE id = ?", (card["id"],)
        )

    initialize()

    account_state = list_accounts()[0]
    assert account_state["balance"] == 200
    assert account_state["net_worth_value"] == -200
    with connect() as connection:
        assert (
            connection.execute(
                "SELECT monthly_reset FROM accounts WHERE id = ?", (card["id"],)
            ).fetchone()["monthly_reset"]
            == 0
        )


def test_manual_account_can_be_edited_and_deleted_with_related_data():
    checking = create_account(
        AccountCreate(
            name="Old name",
            institution="Old bank",
            account_type="checking",
        )
    )
    today = date.today().isoformat()
    add_manual_snapshot(checking["id"], SnapshotCreate(date=today, value=100))
    create_manual_transaction(
        ManualTransactionCreate(
            account_id=checking["id"],
            date=today,
            amount=10,
            payee="Purchase",
        )
    )

    updated = update_account(
        checking["id"],
        AccountUpdate(
            name="Everyday checking",
            institution="New bank",
            account_type="checking",
            account_kind="asset",
            balance=250,
            balance_date=today,
        ),
    )
    assert updated["name"] == "Everyday checking"
    assert list_accounts()[0]["balance"] == 250

    assert delete_account(checking["id"])["deleted"] is True
    assert list_accounts() == []
    assert list_transactions() == []
    with pytest.raises(KeyError, match="Account not found"):
        get_account(checking["id"])


def test_creates_account_and_import_together_from_a_valid_statement():
    statement = b"""Account number,Account name,Symbol,Description,Quantity,Last price,Current value,Type
REDACTED,Roth IRA,VTI,Vanguard,2,$100,$200,Cash
"""
    result = create_account_with_statement(
        AccountCreate(
            name="Fidelity Roth IRA",
            institution="Fidelity",
            account_type="roth_ira",
            tax_treatment="tax_free",
        ),
        "fidelity",
        "positions.csv",
        statement,
        "2026-08-04",
    )

    assert result["account"]["name"] == "Fidelity Roth IRA"
    assert result["import"]["position_count"] == 1
    assert list_accounts()[0]["balance"] == 200
    assert len(list_imports()) == 1


def test_invalid_statement_does_not_leave_an_empty_account_or_upload():
    with pytest.raises(ValueError, match="Could not find Fidelity"):
        create_account_with_statement(
            AccountCreate(
                name="Broken account",
                institution="Fidelity",
                account_type="taxable_brokerage",
            ),
            "fidelity",
            "broken.csv",
            b"not,a,positions,export\n",
            "2026-08-04",
        )

    assert list_accounts() == []
    assert list(settings.upload_dir.iterdir()) == []
