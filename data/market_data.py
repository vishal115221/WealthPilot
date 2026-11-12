
"""Backward-compatible facade for WealthPilot market data."""

import pandas as pd

from data.providers.base import MarketDataProvider
from data.providers.yfinance_provider import YFinanceProvider


def fetch_history(
    symbol: str,
    period: str = "6mo",
    interval: str = "1d",
    *,
    provider=None,
) -> pd.DataFrame:
    """
    Fetch historical candles.

    Supports both:
    - Canonical providers implementing get_historical_candles()
    - Legacy providers implementing fetch_history()
    """
    if not symbol or not symbol.strip():
        raise ValueError("A market symbol is required.")

    selected_provider = provider if provider is not None else YFinanceProvider()
    clean_symbol = symbol.strip()

    if hasattr(selected_provider, "get_historical_candles"):
        return selected_provider.get_historical_candles(
            symbol=clean_symbol,
            period=period,
            interval=interval,
        )

    if hasattr(selected_provider, "fetch_history"):
        return selected_provider.fetch_history(
            clean_symbol,
            period,
            interval,
        )

    raise TypeError(
        "Provider must implement get_historical_candles() "
        "or fetch_history()."
    )
