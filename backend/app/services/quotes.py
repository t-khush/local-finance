from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Protocol

import httpx

from ..config import settings

SYMBOL_PATTERN = re.compile(r"^[A-Z0-9.^:=/-]{1,32}$")
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/"
FINNHUB_QUOTE_URL = "https://finnhub.io/api/v1/quote"
YAHOO_SYMBOL_ALIASES = {
    "BRKA": "BRK-A",
    "BRKB": "BRK-B",
    "BFA": "BF-A",
    "BFB": "BF-B",
}


@dataclass(frozen=True)
class Quote:
    symbol: str
    price: Decimal
    timestamp: int
    provider: str


@dataclass(frozen=True)
class HistoricalPrice:
    symbol: str
    price_date: str
    price: Decimal
    timestamp: int
    provider: str = "yahoo"


class QuoteProvider(Protocol):
    name: str

    async def fetch(self, symbol: str) -> Quote: ...


class YahooQuoteProvider:
    name = "yahoo"

    async def fetch(self, symbol: str) -> Quote:
        yahoo_symbol = to_yahoo_symbol(symbol)
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                f"{YAHOO_CHART_URL}{yahoo_symbol}",
                params={"interval": "1d", "range": "5d"},
                headers={"User-Agent": "local-finance/0.1 (self-hosted)"},
            )
            response.raise_for_status()
            result = response.json().get("chart", {}).get("result") or []
        if not result:
            raise ValueError("No quote returned")
        meta = result[0].get("meta", {})
        price = Decimal(str(meta.get("regularMarketPrice", "0")))
        timestamps = result[0].get("timestamp") or []
        timestamp = int(meta.get("regularMarketTime") or timestamps[-1])
        if price <= 0 or timestamp <= 0:
            raise ValueError("Quote response was incomplete")
        return Quote(symbol, price, timestamp, self.name)


class FinnhubQuoteProvider:
    name = "finnhub"

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def fetch(self, symbol: str) -> Quote:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                FINNHUB_QUOTE_URL,
                params={"symbol": symbol, "token": self.api_key},
            )
            response.raise_for_status()
            data = response.json()
        price = Decimal(str(data.get("c", "0")))
        timestamp = int(data.get("t", 0))
        if price <= 0 or timestamp <= 0:
            raise ValueError("Quote response was incomplete")
        return Quote(symbol, price, timestamp, self.name)


def configured_provider() -> QuoteProvider:
    if settings.quote_provider == "finnhub" and settings.finnhub_api_key:
        return FinnhubQuoteProvider(settings.finnhub_api_key)
    return YahooQuoteProvider()


def to_yahoo_symbol(symbol: str) -> str:
    if symbol in YAHOO_SYMBOL_ALIASES:
        return YAHOO_SYMBOL_ALIASES[symbol]
    return (
        symbol.replace(".", "-")
        if re.fullmatch(r"[A-Z]{1,5}\.[A-Z]", symbol)
        else symbol
    )


def is_cusip(value: str) -> bool:
    """Return whether a 9-character identifier has a valid CUSIP check digit."""
    if not re.fullmatch(r"[0-9A-Z*@#]{9}", value):
        return False

    def numeric(character: str) -> int:
        if character.isdigit():
            return int(character)
        if character.isalpha():
            return ord(character) - ord("A") + 10
        return {"*": 36, "@": 37, "#": 38}[character]

    total = 0
    for index, character in enumerate(value[:8]):
        product = numeric(character) * (2 if index % 2 else 1)
        total += product // 10 + product % 10
    return (10 - total % 10) % 10 == numeric(value[-1])


async def fetch_quotes(symbols: list[str]) -> tuple[list[Quote], list[dict]]:
    provider = configured_provider()
    semaphore = asyncio.Semaphore(4)

    async def fetch_one(symbol: str) -> Quote | dict:
        async with semaphore:
            try:
                return await provider.fetch(symbol)
            except Exception as error:
                return {"symbol": symbol, "reason": str(error)}

    values = await asyncio.gather(*(fetch_one(symbol) for symbol in symbols))
    return (
        [value for value in values if isinstance(value, Quote)],
        [value for value in values if isinstance(value, dict)],
    )


async def fetch_historical_prices(
    symbols: list[str], start_date: str, end_date: str
) -> tuple[list[HistoricalPrice], list[dict]]:
    """Fetch unadjusted daily closes from Yahoo for an inclusive date range."""
    start = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    if end < start or not symbols:
        return [], []
    period1 = int(datetime.combine(start, time.min, tzinfo=UTC).timestamp())
    period2 = int(
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=UTC).timestamp()
    )
    semaphore = asyncio.Semaphore(4)

    async def fetch_one(symbol: str) -> list[HistoricalPrice] | dict:
        async with semaphore:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    response = await client.get(
                        f"{YAHOO_CHART_URL}{to_yahoo_symbol(symbol)}",
                        params={
                            "interval": "1d",
                            "period1": period1,
                            "period2": period2,
                            "events": "history",
                        },
                        headers={"User-Agent": "local-finance/0.1 (self-hosted)"},
                    )
                    response.raise_for_status()
                    result = response.json().get("chart", {}).get("result") or []
                if not result:
                    raise ValueError("No historical prices returned")
                timestamps = result[0].get("timestamp") or []
                quote_groups = result[0].get("indicators", {}).get("quote") or []
                closes = quote_groups[0].get("close") if quote_groups else []
                prices = []
                for timestamp, close in zip(timestamps, closes, strict=False):
                    if close is None:
                        continue
                    price = Decimal(str(close))
                    if price <= 0:
                        continue
                    current_date = quote_date(int(timestamp))
                    if start_date <= current_date <= end_date:
                        prices.append(
                            HistoricalPrice(
                                symbol=symbol,
                                price_date=current_date,
                                price=price,
                                timestamp=int(timestamp),
                            )
                        )
                if not prices:
                    raise ValueError("No usable historical closes returned")
                return prices
            except Exception as error:
                return {"symbol": symbol, "reason": str(error)}

    results = await asyncio.gather(*(fetch_one(symbol) for symbol in symbols))
    prices: list[HistoricalPrice] = []
    errors: list[dict] = []
    for result in results:
        if isinstance(result, dict):
            errors.append(result)
        else:
            prices.extend(result)
    return prices, errors


async def fetch_benchmark_prices(
    symbol: str, start_date: str, end_date: str
) -> list[HistoricalPrice]:
    """Fetch Yahoo adjusted closes for a market benchmark."""
    start = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    if end < start:
        raise ValueError("Benchmark end date must not be before its start date.")
    period1 = int(datetime.combine(start, time.min, tzinfo=UTC).timestamp())
    period2 = int(
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=UTC).timestamp()
    )
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(
            f"{YAHOO_CHART_URL}{to_yahoo_symbol(symbol)}",
            params={
                "interval": "1d",
                "period1": period1,
                "period2": period2,
                "events": "history",
            },
            headers={"User-Agent": "local-finance/0.1 (self-hosted)"},
        )
        response.raise_for_status()
        result = response.json().get("chart", {}).get("result") or []
    if not result:
        raise ValueError("No benchmark history returned")
    timestamps = result[0].get("timestamp") or []
    indicators = result[0].get("indicators", {})
    adjusted_groups = indicators.get("adjclose") or []
    adjusted = adjusted_groups[0].get("adjclose") if adjusted_groups else []
    quote_groups = indicators.get("quote") or []
    closes = quote_groups[0].get("close") if quote_groups else []
    values = adjusted if adjusted and len(adjusted) == len(timestamps) else closes
    prices = []
    for timestamp, close in zip(timestamps, values, strict=False):
        if close is None:
            continue
        price = Decimal(str(close))
        if price <= 0:
            continue
        current_date = quote_date(int(timestamp))
        if start_date <= current_date <= end_date:
            prices.append(
                HistoricalPrice(
                    symbol=symbol,
                    price_date=current_date,
                    price=price,
                    timestamp=int(timestamp),
                    provider="yahoo-adjusted",
                )
            )
    if not prices:
        raise ValueError("No usable benchmark closes returned")
    return prices


def quote_date(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).date().isoformat()
