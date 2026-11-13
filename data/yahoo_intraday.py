"""Yahoo Finance intraday candles for clearly-labelled research fallback data."""

import pandas as pd

from data.normalizer import normalize_ohlcv


YAHOO_INTERVALS = {
    "1 minute": ("1m", 7),
    "5 minutes": ("5m", 60),
    "15 minutes": ("15m", 60),
}


def fetch_yahoo_intraday_candles(
    symbol: str,
    *,
    interval: str = "5 minutes",
    lookback_days: int = 5,
    downloader=None,
) -> pd.DataFrame:
    """Fetch intraday OHLCV from Yahoo Finance; this is not a live broker feed.

    Yahoo's intraday retention is limited and can change. The conservative
    limits here prevent requesting data outside the commonly supported window.
    """
    if not symbol or not symbol.strip():
        raise ValueError("A Yahoo Finance symbol is required.")
    if interval not in YAHOO_INTERVALS:
        raise ValueError(
            f"Unsupported Yahoo intraday interval. Choose one of: {', '.join(YAHOO_INTERVALS)}."
        )
    yahoo_interval, max_days = YAHOO_INTERVALS[interval]
    if isinstance(lookback_days, bool) or not isinstance(lookback_days, int):
        raise ValueError("lookback_days must be a positive integer.")
    if lookback_days <= 0 or lookback_days > max_days:
        raise ValueError(
            f"Yahoo Finance {interval} candles support a lookback from 1 to {max_days} days."
        )

    if downloader is None:
        import yfinance as yf
        downloader = yf.download

    frame = downloader(
        symbol.strip(),
        period=f"{lookback_days}d",
        interval=yahoo_interval,
        auto_adjust=True,
        progress=False,
        threads=False,
    )
    return normalize_ohlcv(frame, symbol=symbol.strip())
