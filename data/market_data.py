"""Backward-compatible facade for WealthPilot market data."""
import pandas as pd
from data.providers.base import MarketDataProvider
from data.providers.yfinance_provider import YFinanceProvider

def fetch_history(
    symbol: str,
    period: str = "6mo",
    interval: str = "1d",
    *,
    provider: MarketDataProvider | None = None,
) -> pd.DataFrame:
    """Fetch standardised candles; existing scanner calls remain compatible."""
    if not symbol or not symbol.strip():
        raise ValueError("A market symbol is required.")

    selected_provider = provider if provider is not None else YFinanceProvider()
    return selected_provider.fetch_history(symbol.strip(), period, interval)
