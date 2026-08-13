from decimal import Decimal

import pytest

from backend.app.parsers import parse_fidelity_csv, parse_schwab_csv
from backend.app.parsers.robinhood import parse_robinhood_text


def test_parses_robinhood_portfolio_summary_and_cash():
    statement = parse_robinhood_text(
        """
        01/01/2026 to 01/31/2026
        Portfolio Summary
        Securities Held in Account Sym/Cusip Acct Type Qty Price Mkt Value
        Est. Dividend Yield % of Total Portfolio
        Acme Incorporated Estimated Yield: 0.00% ACME Margin 2 $10.00
        $20.00 $0.00 80.00%
        Total Securities $20.00
        Brokerage Cash Balance $5.00
        Total Priced Portfolio $25.00
        """
    )

    assert statement.statement_date == "2026-01-31"
    assert statement.total_value == Decimal("25.00")
    assert [position.symbol for position in statement.positions] == [
        "ACME",
        "CASH-USD",
    ]


def test_strips_robinhood_page_headers_with_scrambled_text_order():
    statement = parse_robinhood_text(
        """
        06/01/2026 to 06/30/2026
        Portfolio Summary
        Securities Held in Account Sym/Cusip Acct Type Qty Price Mkt Value
        Est. Dividend Yield % of Total Portfolio
        First Holding Estimated Yield: 0.00% FIRST Margin 1 $10.00
        $10.00 $0.00 50.00%
        Page of 4 44 Portfolio Summary
        Securities Held in Account Sym/Cusip Acct Type Qty Price Mkt Value
        Est. Dividend Yield % of Total Portfolio
        Second Holding Estimated Yield: 0.00% SECOND Margin 2 $5.00
        $10.00 $0.00 50.00%
        Total Securities $20.00
        Brokerage Cash Balance $0.00
        Total Priced Portfolio $20.00
        """
    )

    assert statement.positions[1].name == "Second Holding"


def test_parses_robinhood_trade_dividend_and_split_activity():
    statement = parse_robinhood_text(
        """
        07/01/2026 to 07/31/2026
        Portfolio Summary
        Securities Held in Account Sym/Cusip Acct Type Qty Price Mkt Value
        Est. Dividend Yield % of Total Portfolio
        Acme Incorporated Estimated Yield: 0.00% ACME Margin 7 $11.00
        $77.00 $0.00 77.00%
        Total Securities $77.00
        Brokerage Cash Balance $23.00
        Total Priced Portfolio $100.00
        Account Activity
        Description Symbol Acct Type Transaction Date Qty Price Debit Credit
        Acme Incorporated
        CUSIP: 000000000 ACME Margin Buy 07/03/2026 2 $10.00000 $20.00
        Cash Div: R/D 2026-07-01 P/D 2026-07-08 - 5 shares at 0.2 ACME Margin CDIV 07/08/2026 $1.00
        Acme Incorporated
        CUSIP: 000000000 Margin SPL 07/15/2026 5
        AAPL 07/17/2026 Call $200.00 AAPL Margin BTO 07/10/2026 1 $2.00000 $200.04
        AAPL 07/17/2026 Call $200.00 AAPL Margin STC 07/10/2026 1 $2.10000 $209.94
        """
    )

    assert statement.period_start_date == "2026-07-01"
    assert [activity.action for activity in statement.activities] == [
        "Buy",
        "CDIV",
        "SPL",
        "BTO",
        "STC",
    ]
    assert statement.activities[0].quantity_delta == Decimal("2")
    assert statement.activities[0].cash_delta == Decimal("-20")
    assert statement.activities[2].symbol == "ACME"
    assert statement.activities[2].quantity_delta == Decimal("5")
    assert sum(activity.cash_delta for activity in statement.activities) == Decimal(
        "-9.10"
    )


def test_parses_fidelity_cash_security_and_short_option():
    statement = parse_fidelity_csv(
        """Account number,Account name,Symbol,Description,Quantity,Last price,Current value,Cost basis total,Type
REDACTED,Individual - TOD,SPAXX**,HELD IN MONEY MARKET,,,$5565.13,,Cash
REDACTED,Individual - TOD,VTI,VANGUARD TOTAL STOCK MARKET ETF,148.383,$373.71,$55452.21,$42972.31,Cash
REDACTED,Individual - TOD,-FIG270115C55,FIG JAN 15 2027 $55 CALL,-1,$1.20,-$120.00,$226.33,Cash
""",
        "2026-08-03",
    )

    assert statement.source_account_name == "Individual - TOD"
    assert [position.asset_type for position in statement.positions] == [
        "cash",
        "security",
        "option",
    ]
    assert statement.total_value == Decimal("60897.34")


def test_rejects_a_multi_account_fidelity_export():
    text = """Account number,Account name,Symbol,Description,Quantity,Last price,Current value,Type
1,Brokerage,VTI,Vanguard,1,$100,$100,Cash
2,Roth,VXUS,Vanguard,1,$50,$50,Cash
"""
    with pytest.raises(ValueError, match="multiple accounts"):
        parse_fidelity_csv(text, "2026-08-03")


@pytest.mark.parametrize(
    ("target_name", "target_type", "expected_name", "expected_symbol"),
    [
        ("Fidelity Brokerage", "taxable_brokerage", "Individual - TOD", "VTI"),
        ("Roth IRA", "roth_ira", "ROTH IRA", "VXUS"),
        ("401k", "401k", "META PLATFORMS", "59101F100"),
    ],
)
def test_selects_the_matching_account_from_a_combined_fidelity_export(
    target_name: str,
    target_type: str,
    expected_name: str,
    expected_symbol: str,
):
    text = """Account number,Account name,Symbol,Description,Quantity,Last price,Current value,Type
1,Individual - TOD,VTI,Vanguard,1,$100,$100,Cash
2,ROTH IRA,VXUS,Vanguard,1,$50,$50,Cash
3,META PLATFORMS,59101F100,Target fund,1,$25,$25,
4,Health Savings Account,FXAIX,Fidelity 500,1,$20,$20,Cash
"""

    statement = parse_fidelity_csv(
        text,
        "2026-08-13",
        target_name,
        target_type,
    )

    assert statement.source_account_name == expected_name
    assert [position.symbol for position in statement.positions] == [expected_symbol]


def test_parses_schwab_preamble_cash_and_total():
    statement = parse_schwab_csv(
        '"Positions for account Individual as of 06:00 PM ET, 2026/08/03"\n'
        "\n"
        '"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis","Asset Type"\n'
        '"META","META PLATFORMS","2","$10.00","$20.00","$15.00","Equity"\n'
        '"Cash & Cash Investments","--","--","--","$5.00","--","Cash and Money Market"\n'
        '"Positions Total","","--","--","$25.00","$15.00","--"\n',
        "2026-08-04",
    )

    assert statement.statement_date == "2026-08-03"
    assert statement.total_value == Decimal("25.00")
    assert statement.positions[-1].symbol == "CASH-USD"
