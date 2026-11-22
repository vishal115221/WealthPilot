"""Backward-compatible facade for WealthPilot market data.

Indian-market default is Zerodha Kite. Yahoo Finance is never selected
implicitly; callers must explicitly inject a third-party provider.
"""
import pandas as pd

from data.providers.base import MarketDataProvider
from data.providers.zerodha_provider import ZerodhaMarketDataProvider
from config.capabilities import require_capabilities


def fetch_history(
    symbol: str,
    period: str = "6mo",
    interval: str = "1d",
    *,
    provider=None,
    capability_db_path=None,
) -> pd.DataFrame:
    """Fetch candles from Zerodha by default.

    This returns Zerodha historical OHLCV candles, not a streaming live feed.
    Fresh quote snapshots for paper execution use the separate quote service.
    """
    if not symbol or not symbol.strip():
        raise ValueError("A market symbol is required.")

    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capabilities(("market.india", "exchange.nse", "segment.nse_cash"), **capability_kwargs)
    selected_provider = provider if provider is not None else ZerodhaMarketDataProvider()
    clean_symbol = symbol.strip()

    if hasattr(selected_provider, "get_historical_candles"):
        provider_kwargs = {}
        if isinstance(selected_provider, ZerodhaMarketDataProvider) and capability_db_path is not None:
            provider_kwargs["capability_db_path"] = capability_db_path
        return selected_provider.get_historical_candles(
            symbol=clean_symbol,
            period=period,
            interval=interval,
            **provider_kwargs,
        )

    if hasattr(selected_provider, "fetch_history"):
        return selected_provider.fetch_history(clean_symbol, period, interval)

    raise TypeError(
        "Provider must implement get_historical_candles() or fetch_history()."
    )
