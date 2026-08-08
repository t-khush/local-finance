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
