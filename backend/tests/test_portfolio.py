import asyncio
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from backend.app.config import settings
from backend.app.db import connect, initialize
from backend.app.parsers.common import ParsedStatement, Position, StatementActivity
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
    rebuild_account_history,
    update_account,
)
from backend.app.services.quotes import HistoricalPrice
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


def test_statement_activity_reconciles_then_reports_authoritative_adjustment():
    brokerage = account("Robinhood")
    first = ParsedStatement(
        statement_date="2026-06-30",
        period_start_date="2026-06-01",
        positions=(
            Position("ACME", "Acme", Decimal("10"), Decimal("10"), Decimal("100")),
            Position(
                "CASH-USD",
                "Cash",
                Decimal("50"),
                Decimal("1"),
                Decimal("50"),
                asset_type="cash",
            ),
        ),
        total_value=Decimal("150"),
    )
    import_statement(
        brokerage["id"],
        "robinhood",
        "june.pdf",
        b"june",
        None,
        first,
    )
    second = ParsedStatement(
        statement_date="2026-07-31",
        period_start_date="2026-07-01",
        positions=(
            Position("ACME", "Acme", Decimal("12"), Decimal("12"), Decimal("144")),
            Position(
                "CASH-USD",
                "Cash",
                Decimal("27"),
                Decimal("1"),
                Decimal("27"),
                asset_type="cash",
            ),
        ),
        activities=(
            StatementActivity(
                "2026-07-10",
                "ACME",
                "Acme",
                "Buy",
                quantity_delta=Decimal("2"),
                cash_delta=Decimal("-24"),
                price=Decimal("12"),
            ),
            StatementActivity(
                "2026-07-20",
                "ACME",
                "Dividend",
                "CDIV",
                cash_delta=Decimal("1"),
            ),
        ),
        total_value=Decimal("171"),
    )
    july = import_statement(
        brokerage["id"],
        "robinhood",
        "july.pdf",
        b"july",
        None,
        second,
    )
    assert july["reconciliation"]["status"] == "reconciled"
    assert july["reconciliation"]["difference_count"] == 0

    corrected = ParsedStatement(
        statement_date="2026-08-31",
        positions=(
            Position("ACME", "Acme", Decimal("13"), Decimal("12"), Decimal("156")),
            Position(
                "CASH-USD",
                "Cash",
                Decimal("27"),
                Decimal("1"),
                Decimal("27"),
                asset_type="cash",
            ),
        ),
        activities=(),
        total_value=Decimal("183"),
    )
    august = import_statement(
        brokerage["id"],
        "robinhood",
        "august.pdf",
        b"august",
        None,
        corrected,
    )
    assert august["reconciliation"]["status"] == "anchor_only"
    assert august["reconciliation"]["difference_count"] == 1
    assert august["reconciliation"]["quantity_differences"][0]["adjustment"] == 1
    assert history(brokerage["id"])["points"][-1]["value"] == 183


def test_rebuilds_finalized_and_provisional_daily_history(
    monkeypatch: pytest.MonkeyPatch,
):
    brokerage = account("Robinhood")
    today = date.today()
    first_date = (today - timedelta(days=8)).isoformat()
    second_date = (today - timedelta(days=3)).isoformat()
    first = ParsedStatement(
        statement_date=first_date,
        positions=(
            Position("ACME", "Acme", Decimal("10"), Decimal("10"), Decimal("100")),
            Position(
                "CASH-USD",
                "Cash",
                Decimal("50"),
                Decimal("1"),
                Decimal("50"),
                asset_type="cash",
            ),
        ),
        total_value=Decimal("150"),
    )
    import_statement(
        brokerage["id"], "robinhood", "one.pdf", b"one", None, first
    )
    # A trade on the prior statement date can settle into the next statement's
    # activity ledger, so it must be carried into the following day.
    trade_date = first_date
    second = ParsedStatement(
        statement_date=second_date,
        positions=(
            Position("ACME", "Acme", Decimal("12"), Decimal("12"), Decimal("144")),
            Position(
                "CASH-USD",
                "Cash",
                Decimal("26"),
                Decimal("1"),
                Decimal("26"),
                asset_type="cash",
            ),
        ),
        activities=(
            StatementActivity(
                trade_date,
                "ACME",
                "Acme",
                "Buy",
                quantity_delta=Decimal("2"),
                cash_delta=Decimal("-24"),
                price=Decimal("12"),
            ),
        ),
        total_value=Decimal("170"),
    )
    imported = import_statement(
        brokerage["id"], "robinhood", "two.pdf", b"two", None, second
    )

    async def fake_history(symbols: list[str], start: str, end: str):
        assert symbols == ["ACME"]
        values = []
        current = date.fromisoformat(start)
        while current <= date.fromisoformat(end):
            if current.weekday() < 5:
                values.append(
                    HistoricalPrice(
                        "ACME",
                        current.isoformat(),
                        Decimal("11"),
                        1_700_000_000 + len(values),
                    )
                )
            current += timedelta(days=1)
        return values, []

    monkeypatch.setattr(
        "backend.app.services.portfolio.fetch_historical_prices", fake_history
    )
    result = asyncio.run(rebuild_account_history(brokerage["id"], imported["id"]))

    points = history(brokerage["id"])["points"]
    assert result["status"] == "ready"
    assert any(point["source"] == "reconstructed" for point in points)
    assert any(point["source"] == "provisional" for point in points)
    statement_point = next(point for point in points if point["date"] == second_date)
    assert statement_point["source"] == "statement"
    assert statement_point["value"] == 170
