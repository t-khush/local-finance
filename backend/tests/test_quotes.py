import asyncio

from backend.app.services.quotes import (
    fetch_benchmark_prices,
    is_cusip,
    to_yahoo_symbol,
)


def test_maps_brokerage_class_symbols_for_yahoo():
    assert to_yahoo_symbol("BRKB") == "BRK-B"
    assert to_yahoo_symbol("BRK.B") == "BRK-B"
    assert to_yahoo_symbol("VTI") == "VTI"


def test_detects_cusips_without_treating_normal_tickers_as_cusips():
    assert is_cusip("59101F100") is True
    assert is_cusip("856918651") is True
    assert is_cusip("BRKB") is False


def test_spy_benchmark_uses_yahoo_adjusted_closes(monkeypatch):
    requested = {}

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "chart": {
                    "result": [
                        {
                            "timestamp": [1785715200, 1785801600],
                            "indicators": {
                                "quote": [{"close": [600.0, 606.0]}],
                                "adjclose": [{"adjclose": [590.0, 596.0]}],
                            },
                        }
                    ]
                }
            }

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, **kwargs):
            requested["url"] = url
            requested["params"] = kwargs["params"]
            return Response()

    monkeypatch.setattr(
        "backend.app.services.quotes.httpx.AsyncClient", lambda **_kwargs: Client()
    )
    prices = asyncio.run(fetch_benchmark_prices("SPY", "2026-08-03", "2026-08-04"))

    assert requested["url"].endswith("/SPY")
    assert requested["params"]["interval"] == "1d"
    assert [price.price for price in prices] == [590, 596]
    assert all(price.provider == "yahoo-adjusted" for price in prices)
