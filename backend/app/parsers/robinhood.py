from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader

from ..money import parse_decimal
from .common import ParsedStatement, Position, StatementActivity, StatementParseError

MONEY_TOLERANCE = Decimal("0.011")
STATEMENT_PERIOD_PATTERN = re.compile(
    r"\b(?P<start>\d{2}/\d{2}/\d{4})\s+to\s+"
    r"(?P<end>\d{2}/\d{2}/\d{4})\b"
)
HOLDING_PATTERN = re.compile(
    r"Estimated Yield:\s*(?P<dividend_yield>[\d,.()-]+)%\s+"
    r"(?P<symbol>\S+)\s+"
    r"(?P<account_type>Cash|Margin)\s+"
    r"(?P<quantity>[\d,.()-]+)\s+"
    r"\$(?P<price>[\d,.()-]+)\s+"
    r"\$(?P<market_value>[\d,.()-]+)\s+"
    r"\$(?P<estimated_annual_dividend>[\d,.()-]+)\s+"
    r"(?P<portfolio_percent>[\d,.()-]+)%"
)
TOTAL_SECURITIES_PATTERN = re.compile(r"Total Securities\s+\$(?P<value>[\d,.()-]+)")
CASH_BALANCE_PATTERN = re.compile(r"Brokerage Cash Balance\s+\$(?P<value>[\d,.()-]+)")
PORTFOLIO_TOTAL_PATTERN = re.compile(
    r"Total Priced Portfolio\s+\$(?P<value>[\d,.()-]+)"
)
HOLDINGS_HEADER_PATTERN = re.compile(
    r"Securities Held in Account\s+Sym\s*/\s*Cusip\s+Acct Type\s+Qty\s+"
    r"Price\s+Mkt Value\s+Est\. Dividend Yield\s+% of Total Portfolio",
    re.IGNORECASE,
)
# Robinhood's PDF text layer has emitted both "Page 4 of 44" and
# "Page of 4 44" for the same visual header, depending on the page. Strip
# either ordering before using the text preceding a holding row as its name.
PAGE_DECORATION_PATTERN = re.compile(
    r"Page\s+(?:\d+\s+of\s+\d+|of\s+\d+\s+\d+)", re.IGNORECASE
)
PORTFOLIO_SUMMARY_PATTERN = re.compile(r"Portfolio Summary", re.IGNORECASE)
ACTIVITY_CUSIP_PATTERN = re.compile(
    r"^CUSIP:\s*(?P<cusip>\S+)"
    r"(?:\s+(?P<symbol>[A-Z0-9.^/-]+))?\s+"
    r"(?P<account>Cash|Margin)\s+"
    r"(?P<action>Buy|Sell|JNL|SPL)\s+"
    r"(?P<date>\d{2}/\d{2}/\d{4})(?:\s+(?P<rest>.*))?$"
)
OPTION_ACTIVITY_PATTERN = re.compile(
    r"^(?P<description>.+?)\s+(?P<symbol>[A-Z][A-Z0-9.-]{0,10})\s+"
    r"(?P<account>Cash|Margin)\s+"
    r"(?P<action>BTO|STC|STO|BTC)\s+"
    r"(?P<date>\d{2}/\d{2}/\d{4})\s+"
    r"(?P<quantity>[\d,.()-]+)\s+\$(?P<price>[\d,.()-]+)\s+"
    r"\$(?P<amount>[\d,.()-]+)$"
)
DIVIDEND_ACTIVITY_PATTERN = re.compile(
    r"^(?P<description>Cash Div:.*?)\s+"
    r"(?P<symbol>[A-Z][A-Z0-9.-]{0,10})\s+"
    r"(?P<account>Cash|Margin)\s+CDIV\s+"
    r"(?P<date>\d{2}/\d{2}/\d{4})\s+\$(?P<amount>[\d,.()-]+)$"
)
TRADE_VALUES_PATTERN = re.compile(
    r"^(?P<quantity>[\d,.()-]+)\s+\$(?P<price>[\d,.()-]+)\s+"
    r"\$(?P<amount>[\d,.()-]+)$"
)
ACTIVITY_HEADER_PATTERN = re.compile(
    r"^(?:Account Activity|Description Symbol Acct Type Transaction Date "
    r"Qty Price Debit Credit)$",
    re.IGNORECASE,
)


def _iso_date(value: str) -> str:
    try:
        month, day, year = map(int, value.split("/"))
        return date(year, month, day).isoformat()
    except ValueError as error:
        raise StatementParseError(f"Could not parse statement date: {value}") from error


def _assert_close(actual: Decimal, expected: Decimal, label: str) -> None:
    if abs(actual - expected) > MONEY_TOLERANCE:
        raise StatementParseError(
            f"{label} did not reconcile: parsed {actual:.2f}, statement {expected:.2f}"
        )


def _description_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _option_symbol(description: str, underlying: str) -> str:
    match = re.match(
        r"^[A-Z0-9.-]+\s+(?P<expiration>\d{2}/\d{2}/\d{4})\s+"
        r"(?P<side>Call|Put)\s+\$(?P<strike>[\d,.]+)$",
        description,
        re.IGNORECASE,
    )
    if not match:
        return f"OPTION:{underlying}:{_description_key(description)[:40]}"
    expiration = _iso_date(match.group("expiration")).replace("-", "")
    side = "C" if match.group("side").lower() == "call" else "P"
    strike = match.group("strike").replace(",", "")
    return f"OPTION:{underlying}:{expiration}:{side}:{strike}"


def _parse_robinhood_activities(
    text: str, positions: list[Position]
) -> tuple[StatementActivity, ...]:
    first_header = text.find("Account Activity")
    if first_header < 0:
        return ()
    activity_text = text[first_header:]
    pending_index = activity_text.find("Executed Trades Pending Settlement")
    if pending_index >= 0:
        activity_text = activity_text[:pending_index]

    position_symbols = {
        _description_key(position.name): position.symbol
        for position in positions
        if position.asset_type != "cash"
    }
    cusip_symbols: dict[str, str] = {}
    activities: list[StatementActivity] = []
    pending_description = ""

    for raw_line in activity_text.splitlines():
        line = re.sub(r"\s+", " ", raw_line.replace("\u2212", "-")).strip()
        if not line or PAGE_DECORATION_PATTERN.fullmatch(line):
            continue
        if ACTIVITY_HEADER_PATTERN.fullmatch(line):
            continue

        dividend = DIVIDEND_ACTIVITY_PATTERN.match(line)
        if dividend:
            symbol = dividend.group("symbol").upper()
            amount = parse_decimal(dividend.group("amount"), "dividend amount")
            activities.append(
                StatementActivity(
                    activity_date=_iso_date(dividend.group("date")),
                    symbol=symbol,
                    name=dividend.group("description"),
                    action="CDIV",
                    cash_delta=amount,
                    raw_text=line,
                )
            )
            pending_description = ""
            continue

        option = OPTION_ACTIVITY_PATTERN.match(line)
        if option:
            action = option.group("action")
            quantity = parse_decimal(option.group("quantity"), "option quantity")
            amount = parse_decimal(option.group("amount"), "option amount")
            underlying = option.group("symbol").upper()
            description = option.group("description")
            activities.append(
                StatementActivity(
                    activity_date=_iso_date(option.group("date")),
                    symbol=_option_symbol(description, underlying),
                    name=description,
                    action=action,
                    quantity_delta=(
                        quantity if action in {"BTO", "BTC"} else -quantity
                    ),
                    cash_delta=(
                        -amount if action in {"BTO", "BTC"} else amount
                    ),
                    price=parse_decimal(option.group("price"), "option price"),
                    asset_type="option",
                    raw_text=line,
                )
            )
            pending_description = ""
            continue

        cusip_row = ACTIVITY_CUSIP_PATTERN.match(line)
        if cusip_row:
            action = cusip_row.group("action")
            symbol = (cusip_row.group("symbol") or "").upper() or None
            cusip = cusip_row.group("cusip")
            if symbol:
                cusip_symbols[cusip] = symbol
            elif action == "SPL":
                symbol = cusip_symbols.get(cusip) or position_symbols.get(
                    _description_key(pending_description)
                )

            # Cash-to-margin journal pairs do not change aggregate ownership or
            # account cash, so they are deliberately omitted.
            if action == "JNL":
                pending_description = ""
                continue

            rest = (cusip_row.group("rest") or "").strip()
            if action == "SPL":
                if symbol and rest:
                    quantity = parse_decimal(rest.rstrip("S"), "split quantity")
                    if rest.endswith("S"):
                        quantity = -quantity
                    activities.append(
                        StatementActivity(
                            activity_date=_iso_date(cusip_row.group("date")),
                            symbol=symbol,
                            name=pending_description or symbol,
                            action=action,
                            quantity_delta=quantity,
                            raw_text=line,
                        )
                    )
                pending_description = ""
                continue

            values = TRADE_VALUES_PATTERN.match(rest)
            if symbol and values:
                quantity = parse_decimal(values.group("quantity"), "trade quantity")
                amount = parse_decimal(values.group("amount"), "trade amount")
                activities.append(
                    StatementActivity(
                        activity_date=_iso_date(cusip_row.group("date")),
                        symbol=symbol,
                        name=pending_description or symbol,
                        action=action,
                        quantity_delta=quantity if action == "Buy" else -quantity,
                        cash_delta=-amount if action == "Buy" else amount,
                        price=parse_decimal(values.group("price"), "trade price"),
                        raw_text=line,
                    )
                )
            pending_description = ""
            continue

        # Security descriptions are printed on the line immediately before a
        # CUSIP activity row. Page furniture and option activity are consumed
        # above, leaving only useful description text here.
        pending_description = line

    return tuple(activities)


def extract_pdf_text(pdf_bytes: bytes) -> tuple[str, int]:
    try:
        reader = PdfReader(BytesIO(pdf_bytes))
        if reader.is_encrypted and reader.decrypt("") == 0:
            raise StatementParseError(
                "The PDF is password-protected. Save an unlocked copy and try again."
            )
        pages = [(page.extract_text() or "").rstrip() for page in reader.pages]
    except StatementParseError:
        raise
    except Exception as error:
        raise StatementParseError(
            f"Could not extract text from the PDF: {error}"
        ) from error

    text = "\n\f\n".join(pages).strip()
    if len(re.sub(r"\s+", "", text)) < 20:
        raise StatementParseError(
            "The PDF does not contain enough selectable text. "
            "Image-only statements need local OCR before they can be imported."
        )
    return f"{text}\n", len(pages)


def parse_robinhood_text(text: str) -> ParsedStatement:
    normalized = re.sub(
        r"\s+", " ", text.replace("\u00a0", " ").replace("\u2212", "-")
    ).strip()
    period_match = STATEMENT_PERIOD_PATTERN.search(normalized)
    if period_match is None:
        raise StatementParseError("Could not find the Robinhood statement period.")

    period_start_date = _iso_date(period_match.group("start"))
    statement_date = _iso_date(period_match.group("end"))
    section_start = normalized.find("Securities Held in Account")
    if section_start < 0:
        raise StatementParseError("Could not find the Robinhood portfolio summary.")

    summary = normalized[section_start:]
    securities_total_match = TOTAL_SECURITIES_PATTERN.search(summary)
    if securities_total_match is None:
        raise StatementParseError("Could not find Total Securities.")

    holdings_text = summary[: securities_total_match.start()]
    positions: list[Position] = []
    description_start = 0
    for match in HOLDING_PATTERN.finditer(holdings_text):
        description = holdings_text[description_start : match.start()]
        description = HOLDINGS_HEADER_PATTERN.sub(" ", description)
        description = PAGE_DECORATION_PATTERN.sub(" ", description)
        description = PORTFOLIO_SUMMARY_PATTERN.sub(" ", description)
        description = re.sub(r"\s+", " ", description).strip()
        symbol = match.group("symbol").upper()
        if not description:
            raise StatementParseError(f"Could not find a description for {symbol}.")
        quantity = parse_decimal(match.group("quantity"), f"{symbol} quantity")
        price = parse_decimal(match.group("price"), f"{symbol} price")
        market_value = parse_decimal(
            match.group("market_value"), f"{symbol} market value"
        )
        _assert_close(quantity * price, market_value, f"{symbol} market value")
        positions.append(
            Position(
                symbol=symbol,
                name=description,
                quantity=quantity,
                price=price,
                market_value=market_value,
            )
        )
        description_start = match.end()

    expected_rows = holdings_text.count("Estimated Yield:")
    if not positions:
        raise StatementParseError(
            "No holdings were found in the Robinhood portfolio summary."
        )
    if expected_rows != len(positions):
        raise StatementParseError(
            f"{expected_rows - len(positions)} Robinhood holding row(s) did not "
            "match the supported format."
        )

    totals_text = summary[securities_total_match.start() :]
    cash_match = CASH_BALANCE_PATTERN.search(totals_text)
    portfolio_match = PORTFOLIO_TOTAL_PATTERN.search(totals_text)
    if cash_match is None or portfolio_match is None:
        raise StatementParseError("Could not find all Robinhood portfolio totals.")

    securities_total = parse_decimal(securities_total_match.group("value"))
    cash_balance = parse_decimal(cash_match.group("value"))
    portfolio_total = parse_decimal(portfolio_match.group("value"))
    _assert_close(
        sum((position.market_value for position in positions), Decimal(0)),
        securities_total,
        "Total Securities",
    )
    _assert_close(
        securities_total + cash_balance,
        portfolio_total,
        "Total Priced Portfolio",
    )
    positions.append(
        Position(
            symbol="CASH-USD",
            name="Brokerage Cash Balance",
            quantity=cash_balance,
            price=Decimal(1),
            market_value=cash_balance,
            asset_type="cash",
        )
    )
    activities = _parse_robinhood_activities(text, positions)
    return ParsedStatement(
        statement_date=statement_date,
        positions=tuple(positions),
        total_value=portfolio_total,
        period_start_date=period_start_date,
        activities=activities,
        extracted_text=text,
    )


def parse_robinhood_pdf(pdf_bytes: bytes) -> ParsedStatement:
    text, _ = extract_pdf_text(pdf_bytes)
    return parse_robinhood_text(text)
