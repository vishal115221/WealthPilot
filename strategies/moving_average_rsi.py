"""Simple educational long-only strategy for research/backtesting."""
import pandas as pd
from scanner.indicators import add_indicators


def generate_signals(prices: pd.DataFrame) -> pd.DataFrame:
    frame = add_indicators(prices)
    frame["Signal"] = 0
    entry = (frame["Close"] > frame["SMA_20"]) & (frame["SMA_20"] > frame["SMA_50"]) & frame["RSI_14"].between(45, 70)
    exit_ = (frame["Close"] < frame["SMA_20"]) | (frame["RSI_14"] >= 75)
    frame.loc[entry, "Signal"] = 1
    frame.loc[exit_, "Signal"] = -1
    return frame
