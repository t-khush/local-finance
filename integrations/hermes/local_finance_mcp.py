#!/usr/bin/env python3
"""Local-only MCP tools for recording Local Finance expenses from Hermes."""

from __future__ import annotations

from typing import Any

from local_finance_client import add_expense as create_expense
from local_finance_client import delete_transaction as remove_transaction
from local_finance_client import edit_transaction as update_transaction
from local_finance_client import list_spending_accounts as get_spending_accounts
from local_finance_client import read_transactions as get_transactions
from mcp.server.fastmcp import FastMCP

SERVER_NAME = "local-finance-expenses"
mcp = FastMCP(
    SERVER_NAME,
    instructions=(
        "Use these tools only to record completed purchases that the user "
        "explicitly reports. Never record hypothetical spending. Call "
        "add_expense exactly once per purchase. "
        "Only edit or delete a transaction after an explicit user request. "
        "Read transactions first to obtain its exact ID. If the account or "
        "target transaction is unclear, ask the user instead of guessing."
    ),
)


@mcp.tool()
def list_spending_accounts() -> dict[str, Any]:
    """List eligible purchase-account names without exposing their balances."""
    return get_spending_accounts()


@mcp.tool()
def read_transactions(
    limit: int = 50,
    account_name: str = "",
    start_date: str = "",
    end_date: str = "",
    category: str = "",
    search: str = "",
) -> dict[str, Any]:
    """Read transaction history without changing any Local Finance data.

    Args:
        limit: Maximum results to return, from 1 to 200.
        account_name: Optional exact account name.
        start_date: Optional earliest date as YYYY-MM-DD.
        end_date: Optional latest date as YYYY-MM-DD.
        category: Optional exact category name.
        search: Optional text found in the merchant or notes.
    """
    return get_transactions(
        limit=limit,
        account_name=account_name,
        start_date=start_date,
        end_date=end_date,
        category=category,
        search=search,
    )


@mcp.tool()
def add_expense(
    amount: float,
    payee: str,
    account_name: str = "",
    category: str = "Other",
    transaction_date: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record one purchase without changing balances, snapshots, or net worth.

    Args:
        amount: Positive purchase amount in dollars.
        payee: Merchant or short purchase description.
        account_name: Exact Local Finance account name. Omit only if one exists.
        category: Groceries, Dining, Housing, Utilities, Transportation,
            Shopping, Health, Entertainment, Travel, Subscriptions, Insurance,
            Taxes, Education, Gifts, or Other.
        transaction_date: Purchase date as YYYY-MM-DD; defaults to today.
        notes: Optional extra detail supplied by the user.
    """
    return create_expense(
        amount=amount,
        payee=payee,
        account_name=account_name,
        category=category,
        transaction_date=transaction_date,
        notes=notes,
    )


@mcp.tool()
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
    """Edit one manual transaction explicitly selected by the user.

    Obtain transaction_id from read_transactions. Omitted fields stay unchanged.
    Synced provider transactions cannot be edited.
    """
    return update_transaction(
        transaction_id=transaction_id,
        amount=amount,
        payee=payee,
        account_name=account_name,
        category=category,
        transaction_date=transaction_date,
        notes=notes,
        direction=direction,
    )


@mcp.tool()
def delete_transaction(transaction_id: str, confirm: bool = False) -> dict[str, Any]:
    """Delete one manual transaction after the user explicitly requests deletion.

    Obtain transaction_id from read_transactions and set confirm=true only after
    the user clearly identifies the transaction to delete. Synced provider
    transactions cannot be deleted.
    """
    return remove_transaction(transaction_id=transaction_id, confirm=confirm)


if __name__ == "__main__":
    mcp.run(transport="stdio")
