from __future__ import annotations

import csv
from decimal import Decimal
from io import StringIO

from ..money import parse_decimal
from .common import ParsedStatement, Position, StatementParseError, normalize_header

REQUIRED_HEADERS = {"symbol", "description", "currentvalue", "type"}


def _optional_money(value: str, label: str) -> Decimal | None:
    if not value.strip() or value.strip().lower() in {"--", "n/a", "na"}:
        return None
    return parse_decimal(value, label)


def parse_fidelity_csv(text: str, statement_date: str) -> ParsedStatement:
    if not text.strip():
        raise StatementParseError("The Fidelity CSV is empty.")
    first_line = next(line for line in text.splitlines() if line.strip())
    delimiter = "\t" if first_line.count("\t") > first_line.count(",") else ","
    rows = list(csv.reader(StringIO(text.removeprefix("\ufeff")), delimiter=delimiter))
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
            "Could not find Fidelity's Symbol, Description, Current Value, "
            "and Type columns."
        )
    indexes = {
        normalize_header(header): index
        for index, header in enumerate(rows[header_index])
    }

    def value(row: list[str], header: str) -> str:
        index = indexes.get(header)
        return row[index].strip() if index is not None and index < len(row) else ""

    positions: list[Position] = []
    account_names: set[str] = set()
    account_numbers: set[str] = set()
    for row in rows[header_index + 1 :]:
        raw_symbol = value(row, "symbol")
        current_value = value(row, "currentvalue")
        if not raw_symbol:
            continue
        if not current_value:
            raise StatementParseError(
                f"The Fidelity holding {raw_symbol} is missing its current value."
            )
        if value(row, "accountname"):
            account_names.add(value(row, "accountname"))
        if value(row, "accountnumber"):
            account_numbers.add(value(row, "accountnumber"))

        market_value = parse_decimal(current_value, "current value")
        raw_quantity = value(row, "quantity")
        raw_price = value(row, "lastprice")
        cash = not raw_quantity and not raw_price
        symbol = "CASH-USD" if cash else raw_symbol.rstrip("*").upper()
        option = symbol.startswith("-")
        positions.append(
            Position(
                symbol=symbol,
                name=value(row, "description") or symbol,
                quantity=(
                    market_value
                    if cash
                    else parse_decimal(raw_quantity, f"{symbol} quantity")
                ),
                price=(
                    Decimal(1)
                    if cash
                    else _optional_money(raw_price, f"{symbol} last price")
                ),
                market_value=market_value,
                cost_basis=(
                    None
                    if cash
                    else _optional_money(
                        value(row, "costbasistotal"), f"{symbol} cost basis"
                    )
                ),
                asset_type="cash" if cash else "option" if option else "security",
            )
        )

    if not positions:
        raise StatementParseError("No Fidelity positions were found.")
    if len(account_numbers) > 1 or len(account_names) > 1:
        raise StatementParseError(
            "This Fidelity CSV contains multiple accounts. "
            "Import one account at a time."
        )
    return ParsedStatement(
        statement_date=statement_date,
        positions=tuple(positions),
        total_value=sum((position.market_value for position in positions), Decimal(0)),
        source_account_name=next(iter(account_names), None),
    )
