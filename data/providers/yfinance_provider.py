"""Yahoo Finance historical adapter for research only."""
import yfinance as yf
import pandas as pd
from data.normalizer import normalize_ohlcv

class YFinanceProvider:
    name = "yfinance"

    def fetch_history(
        self, symbol: str, period: str = "6mo", interval: str = "1d"
    ) -> pd.DataFrame:
        if not symbol or not symbol.strip():
            raise ValueError("A market symbol is required.")

        frame = yf.download(
            symbol.strip(),
            period=period,
            interval=interval,
            auto_adjust=True,
            progress=False,
            threads=False,
        )
        return normalize_ohlcv(frame, symbol=symbol.strip())
