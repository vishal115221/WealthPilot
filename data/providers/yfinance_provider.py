
"""Yahoo Finance historical-data provider for research."""

import yfinance as yf
import pandas as pd

from data.normalizer import normalize_ohlcv


class YFinanceProvider:
    name = "yfinance"

    def fetch_history(
        self, symbol: str, period: str = "6mo", interval: str = "1d"
    ) -> pd.DataFrame:
        """Legacy-compatible historical data method."""
        if not symbol or not symbol.strip():
            raise ValueError("A market symbol is required.")

        clean_symbol = symbol.strip()

        frame = yf.download(
            clean_symbol,
            period=period,
            interval=interval,
            auto_adjust=True,
            progress=False,
            threads=False,
        )

        return normalize_ohlcv(frame, symbol=clean_symbol)

    def get_historical_candles(
        self, symbol: str, period: str = "6mo", interval: str = "1d"
    ) -> pd.DataFrame:
        """Canonical provider interface."""
        return self.fetch_history(symbol, period, interval)
