import pandas as pd
from data.providers.base import MarketDataProvider, validate_candles


def get_historical_candles(
    provider: MarketDataProvider,
    symbol: str,
    period: str = "6mo",
    interval: str = "1d",
) -> pd.DataFrame:
    if not symbol or not symbol.strip():
        raise ValueError("A market symbol is required.")

    frame = provider.get_historical_candles(
        symbol=symbol.strip(),
        period=period,
        interval=interval,
    )
    return validate_candles(frame)
