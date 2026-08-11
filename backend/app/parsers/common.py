from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path


class StatementParseError(ValueError):
    pass


@dataclass(frozen=True)
class Position:
    symbol: str
    name: str
    quantity: Decimal
    price: Decimal | None
    market_value: Decimal
    cost_basis: Decimal | None = None
    currency: str = "USD"
    asset_type: str = "security"


@dataclass(frozen=True)
class StatementActivity:
    activity_date: str
    symbol: str | None
    name: str
    action: str
    quantity_delta: Decimal = Decimal(0)
    cash_delta: Decimal = Decimal(0)
    price: Decimal | None = None
    asset_type: str = "security"
    settlement_date: str | None = None
    raw_text: str = ""


@dataclass(frozen=True)
class ParsedStatement:
    statement_date: str
    positions: tuple[Position, ...]
    total_value: Decimal
    period_start_date: str | None = None
    activities: tuple[StatementActivity, ...] = ()
    source_account_name: str | None = None
    extracted_text: str | None = None


def normalize_header(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.strip("* ").lower())


def infer_date_from_filename(filename: str) -> str | None:
    stem = Path(filename).stem
    iso = re.search(r"\b(20\d{2})[-_](\d{1,2})[-_](\d{1,2})\b", stem)
    if iso:
        try:
            return date(*map(int, iso.groups())).isoformat()
        except ValueError:
            pass
    named = re.search(
        r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[-_ ]"
        r"(\d{1,2})[-_ ](20\d{2})\b",
        stem,
        re.IGNORECASE,
    )
    if named:
        try:
            return (
                datetime.strptime("-".join(named.groups()), "%b-%d-%Y")
                .date()
                .isoformat()
            )
        except ValueError:
            pass
    return None
