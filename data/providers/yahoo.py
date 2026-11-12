
"""Backward-compatible Yahoo Finance provider adapter."""

import pandas as pd

from data.providers.yfinance_provider import YFinanceProvider


class YahooFinanceProvider:
    name = "yahoo_finance"

    def get_historical_candles(
        self, symbol: str, period: str = "6mo", interval: str = "1d"
    ) -> pd.DataFrame:
        return YFinanceProvider().get_historical_candles(
            symbol=symbol,
            period=period,
            interval=interval,
        )
