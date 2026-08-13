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


def _choose_account(
    grouped_rows: dict[tuple[str, str], list[list[str]]],
    target_account_name: str | None,
    target_account_type: str | None,
) -> tuple[str, str]:
    keys = list(grouped_rows)
    if len(keys) == 1:
        return keys[0]
    if not target_account_name and not target_account_type:
        raise StatementParseError(
            "This Fidelity CSV contains multiple accounts. "
            "Import one account at a time."
        )

    target_name = normalize_header(target_account_name or "")
    exact = [key for key in keys if normalize_header(key[1]) == target_name]
    if len(exact) == 1:
        return exact[0]

    def source_name(key: tuple[str, str]) -> str:
        return normalize_header(key[1])

    matchers = {
        "taxable_brokerage": lambda value: any(
            token in value for token in ("individual", "tod", "brokerage")
        ),
        "roth_ira": lambda value: "roth" in value,
        "traditional_ira": lambda value: "ira" in value and "roth" not in value,
        "401k": lambda value: any(
            token in value for token in ("401", "workplace", "retirement")
        ),
    }
    matcher = matchers.get(target_account_type or "")
    matched = [key for key in keys if matcher and matcher(source_name(key))]
    if len(matched) == 1:
        return matched[0]

    if target_account_type == "401k":
        retail_tokens = (
            "individual",
            "tod",
            "brokerage",
            "ira",
            "hsa",
            "healthsavings",
        )
        workplace = [
            key
            for key in keys
            if not any(token in source_name(key) for token in retail_tokens)
        ]
        if len(workplace) == 1:
            return workplace[0]

    labels = sorted({key[1] or "Unnamed Fidelity account" for key in keys})
    target = target_account_name or target_account_type or "the selected account"
    raise StatementParseError(
        f"This Fidelity CSV contains multiple accounts, but Local Finance could not "
        f"determine which one belongs to {target}. Available Fidelity labels: "
        f"{', '.join(labels)}."
    )


def parse_fidelity_csv(
    text: str,
    statement_date: str,
    target_account_name: str | None = None,
    target_account_type: str | None = None,
) -> ParsedStatement:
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

    grouped_rows: dict[tuple[str, str], list[list[str]]] = {}
    for row in rows[header_index + 1 :]:
        raw_symbol = value(row, "symbol")
        if not raw_symbol:
            continue
        key = (value(row, "accountnumber"), value(row, "accountname"))
        grouped_rows.setdefault(key, []).append(row)

    if not grouped_rows:
        raise StatementParseError("No Fidelity positions were found.")
    selected_key = _choose_account(
        grouped_rows, target_account_name, target_account_type
    )

    positions: list[Position] = []
    for row in grouped_rows[selected_key]:
        raw_symbol = value(row, "symbol")
        current_value = value(row, "currentvalue")
        if not current_value:
            raise StatementParseError(
                f"The Fidelity holding {raw_symbol} is missing its current value."
            )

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
    return ParsedStatement(
        statement_date=statement_date,
        positions=tuple(positions),
        total_value=sum((position.market_value for position in positions), Decimal(0)),
        source_account_name=selected_key[1] or None,
    )
