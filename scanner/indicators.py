"""Technical indicators used by the sample scanner."""
import pandas as pd


def add_indicators(frame: pd.DataFrame) -> pd.DataFrame:
    if "Close" not in frame:
        raise ValueError("Input data must contain Close.")
    result = frame.copy()
    close = result["Close"].astype(float)
    result["SMA_20"] = close.rolling(20).mean()
    result["SMA_50"] = close.rolling(50).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, float("nan"))
    result["RSI_14"] = 100 - (100 / (1 + rs))
    return result
