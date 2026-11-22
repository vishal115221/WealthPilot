"""Validated historical-candle service with Zerodha as its default provider."""
import pandas as pd

from data.providers.base import MarketDataProvider, validate_candles
from data.providers.zerodha_provider import ZerodhaMarketDataProvider


def get_historical_candles(
    provider: MarketDataProvider | None = None,
    symbol: str = "",
    period: str = "6mo",
    interval: str = "1d",
) -> pd.DataFrame:
    """Fetch and validate candles; injected providers are intended for tests.

    Production calls default to Zerodha Kite. No third-party fallback is used.
    """
    if not symbol or not symbol.strip():
        raise ValueError("A market symbol is required.")

    selected_provider = provider if provider is not None else ZerodhaMarketDataProvider()
    frame = selected_provider.get_historical_candles(
        symbol=symbol.strip(),
        period=period,
        interval=interval,
    )
    return validate_candles(frame)
