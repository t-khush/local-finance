from __future__ import annotations

import csv
import re
from datetime import date
from decimal import Decimal
from io import StringIO

from ..money import parse_decimal
from .common import ParsedStatement, Position, StatementParseError, normalize_header

REQUIRED_HEADERS = {"symbol", "description", "qtyquantity", "mktvalmarketvalue"}


def _optional_money(value: str, label: str) -> Decimal | None:
    if not value.strip() or value.strip().lower() in {"--", "n/a", "na"}:
        return None
    return parse_decimal(value, label)


def _detect_date(rows: list[list[str]], header_index: int) -> str | None:
    preamble = " ".join(cell for row in rows[:header_index] for cell in row)
    match = re.search(
        r"\bas\s+of\b.*?\b(?:(20\d{2})/(\d{1,2})/(\d{1,2})|"
        r"(\d{1,2})/(\d{1,2})/(20\d{2}))\b",
        preamble,
        re.IGNORECASE,
    )
    if not match:
        return None
    try:
        if match.group(1):
            year, month, day = map(int, match.group(1, 2, 3))
        else:
            month, day, year = map(int, match.group(4, 5, 6))
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_schwab_csv(text: str, fallback_date: str) -> ParsedStatement:
    if not text.strip():
        raise StatementParseError("The Schwab CSV is empty.")
    rows = list(csv.reader(StringIO(text.removeprefix("\ufeff"))))
    header_index = next(
        (
            index
            for index, row in enumerate(rows)
            if REQUIRED_HEADERS.issubset({normalize_header(cell) for cell in row})
        ),
        None,
    )
    if header_index is None:
        raise StatementParseError(
            "Could not find Schwab's Symbol, Description, Qty (Quantity), "
            "and Mkt Val (Market Value) columns."
        )
    indexes = {
        normalize_header(header): index
        for index, header in enumerate(rows[header_index])
    }

    def value(row: list[str], header: str) -> str:
        index = indexes.get(header)
        return row[index].strip() if index is not None and index < len(row) else ""

    positions: list[Position] = []
    statement_total: Decimal | None = None
    total_names = {
        "totalaccount",
        "totalaccountvalue",
        "accounttotal",
        "accounttotalvalue",
        "positionstotal",
    }
    for row in rows[header_index + 1 :]:
        raw_symbol = value(row, "symbol")
        if not raw_symbol:
            continue
        if normalize_header(raw_symbol) in total_names:
            statement_total = _optional_money(
                value(row, "mktvalmarketvalue"), "total account value"
            )
            continue

        market_value = parse_decimal(
            value(row, "mktvalmarketvalue"), f"{raw_symbol} market value"
        )
        raw_quantity = value(row, "qtyquantity")
        raw_price = value(row, "price")
        raw_asset_type = value(row, "assettype")
        normalized_symbol = normalize_header(raw_symbol)
        cash = normalized_symbol in {"cashcashinvestments", "cashcashinvestment"} or (
            "cash" in normalize_header(raw_asset_type)
            and not raw_quantity
            and not raw_price
        )
        option = "option" in normalize_header(raw_asset_type)
        symbol = (
            "CASH-USD"
            if cash
            else raw_symbol.rstrip("*").strip().upper().replace("/", "-")
        )
        if option and not symbol.startswith("-"):
            symbol = f"-{symbol}"
        description = value(row, "description")
        positions.append(
            Position(
                symbol=symbol,
                name=(
                    "Cash & Cash Investments"
                    if cash and description in {"", "--"}
                    else description or symbol
                ),
                quantity=(
                    market_value
                    if cash
                    else parse_decimal(raw_quantity, f"{symbol} quantity")
                ),
                price=(
                    Decimal(1)
                    if cash
                    else _optional_money(raw_price, f"{symbol} price")
                ),
                market_value=market_value,
                cost_basis=(
                    None
                    if cash
                    else _optional_money(
                        value(row, "costbasis"), f"{symbol} cost basis"
                    )
                ),
                asset_type="cash" if cash else "option" if option else "security",
            )
        )

    if not positions:
        raise StatementParseError("No Schwab positions were found.")
    total = sum((position.market_value for position in positions), Decimal(0))
    if statement_total is not None:
        tolerance = max(Decimal("0.02"), Decimal(len(positions)) * Decimal("0.01"))
        if abs(total - statement_total) > tolerance:
            raise StatementParseError(
                f"Schwab positions total {total:.2f}, but the statement says "
                f"{statement_total:.2f}. Nothing was imported."
            )
    return ParsedStatement(
        statement_date=_detect_date(rows, header_index) or fallback_date,
        positions=tuple(positions),
        total_value=total,
    )
