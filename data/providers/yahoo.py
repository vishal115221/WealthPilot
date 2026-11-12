import pandas as pd
from data.market_data import fetch_history
from data.providers.base import validate_candles


class YahooFinanceProvider:
    name = "yahoo_finance"

    def get_historical_candles(
        self, symbol: str, period: str = "6mo", interval: str = "1d"
    ) -> pd.DataFrame:
        raw = fetch_history(symbol=symbol, period=period, interval=interval)
        return validate_candles(raw)
