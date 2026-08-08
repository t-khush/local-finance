from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    app_name: str
    data_dir: Path
    database_path: Path
    upload_dir: Path
    quote_provider: str
    finnhub_api_key: str | None
    daily_price_refresh: bool
    daily_price_refresh_hour: int


def load_settings() -> Settings:
    data_dir = Path(os.getenv("APP_DATA_DIR", "./data")).resolve()
    provider = os.getenv("QUOTE_PROVIDER", "yahoo").strip().lower()
    if provider not in {"yahoo", "finnhub"}:
        provider = "yahoo"
    hour = int(os.getenv("DAILY_PRICE_REFRESH_HOUR", "22"))
    return Settings(
        app_name="Local Finance",
        data_dir=data_dir,
        database_path=data_dir / "local-finance.sqlite3",
        upload_dir=data_dir / "uploads",
        quote_provider=provider,
        finnhub_api_key=os.getenv("FINNHUB_API_KEY") or None,
        daily_price_refresh=env_bool("DAILY_PRICE_REFRESH", True),
        daily_price_refresh_hour=max(0, min(23, hour)),
    )


settings = load_settings()
