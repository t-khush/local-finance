from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
MICRO = Decimal("0.000001")


def parse_decimal(value: str, label: str = "number") -> Decimal:
    raw = value.strip()
    negative = raw.startswith("(") and raw.endswith(")")
    normalized = (
        raw.replace("$", "")
        .replace(",", "")
        .replace("%", "")
        .replace("−", "-")
        .replace("(", "")
        .replace(")", "")
        .strip()
    )
    try:
        number = Decimal(normalized)
    except InvalidOperation as error:
        raise ValueError(f"Could not parse {label}: {value or '(blank)'}") from error
    return -number if negative else number


def to_minor(value: Decimal) -> int:
    return int((value.quantize(CENT, rounding=ROUND_HALF_UP) * 100).to_integral())


def from_minor(value: int) -> float:
    return value / 100


def to_micros(value: Decimal) -> int:
    return int(
        (value.quantize(MICRO, rounding=ROUND_HALF_UP) * 1_000_000).to_integral()
    )


def from_micros(value: int) -> float:
    return value / 1_000_000
