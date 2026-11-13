from __future__ import annotations

from typing import Protocol
import pandas as pd

from data.normalizer import normalize_datetime_index

REQUIRED_COLUMNS = ["Open", "High", "Low", "Close", "Volume"]


class MarketDataProvider(Protocol):
    name: str

    def get_historical_candles(
        self, symbol: str, period: str = "6mo", interval: str = "1d"
    ) -> pd.DataFrame:
        ...


def validate_candles(frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("Market data must be a pandas DataFrame.")

    if frame.empty:
        raise ValueError("No market candles were returned.")

    result = frame.copy()

    if isinstance(result.columns, pd.MultiIndex):
        result.columns = result.columns.get_level_values(0)

    missing = set(REQUIRED_COLUMNS).difference(result.columns)
    if missing:
        raise ValueError(f"Market data missing columns: {sorted(missing)}")

    result = result.loc[:, REQUIRED_COLUMNS].copy()

    for column in REQUIRED_COLUMNS:
        result[column] = pd.to_numeric(result[column], errors="coerce")

    result = result.dropna(subset=["Open", "High", "Low", "Close"])

    if result.empty:
        raise ValueError("No valid OHLC candles remain.")

    if (result[["Open", "High", "Low", "Close"]] <= 0).any().any():
        raise ValueError("OHLC prices must be positive.")

    if (result["High"] < result[["Open", "Close", "Low"]].max(axis=1)).any():
        raise ValueError("Invalid candle High.")

    if (result["Low"] > result[["Open", "Close", "High"]].min(axis=1)).any():
        raise ValueError("Invalid candle Low.")

    result["Volume"] = result["Volume"].fillna(0).clip(lower=0)
    result.index = normalize_datetime_index(result.index)
    result = result.loc[~result.index.isna()]
    result = result[~result.index.duplicated(keep="last")].sort_index()

    if result.empty:
        raise ValueError("No valid timestamps remain.")

    result.index.name = "Date"
    return result
