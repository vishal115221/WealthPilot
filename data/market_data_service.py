"""Validated historical-candle service with Zerodha as its default provider."""
import pandas as pd

from data.providers.base import MarketDataProvider, validate_candles
from data.providers.zerodha_provider import ZerodhaMarketDataProvider
from config.capabilities import require_capabilities


def get_historical_candles(
    symbol: str,
    period: str = "6mo",
    interval: str = "1d",
    *,
    provider: MarketDataProvider | None = None,
    capability_db_path=None,
) -> pd.DataFrame:
    """Fetch and validate candles; provider injection supports isolated tests.

    Production calls default to Zerodha Kite. No third-party fallback is used.
    """
    if not symbol or not symbol.strip():
        raise ValueError("A market symbol is required.")

    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capabilities(("market.india", "exchange.nse"), **capability_kwargs)
    selected_provider = provider if provider is not None else ZerodhaMarketDataProvider()
    frame = selected_provider.get_historical_candles(
        symbol=symbol.strip(),
        period=period,
        interval=interval,
    )
    return validate_candles(frame)
