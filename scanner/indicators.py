"""Technical indicators used by the WealthPilot research scanner."""
import pandas as pd


def add_indicators(frame: pd.DataFrame) -> pd.DataFrame:
    """Return a copy with trend, momentum, volatility and volume indicators."""
    if "Close" not in frame:
        raise ValueError("Input data must contain Close.")

    result = frame.copy()
    close = result["Close"].astype(float)

    result["SMA_20"] = close.rolling(20).mean()
    result["SMA_50"] = close.rolling(50).mean()
    result["EMA_20"] = close.ewm(span=20, adjust=False).mean()

    delta = close.diff()
    # Wilder smoothing matches the intraday RSI implementation.
    gain = delta.clip(lower=0).ewm(
        alpha=1 / 14, adjust=False, min_periods=14
    ).mean()
    loss = (-delta.clip(upper=0)).ewm(
        alpha=1 / 14, adjust=False, min_periods=14
    ).mean()
    rs = gain / loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    # A zero average loss means RSI is 100 when gains exist; a flat
    # market with no gains or losses is neutral at 50.
    rsi = rsi.mask((loss == 0) & (gain > 0), 100)
    rsi = rsi.mask((loss == 0) & (gain == 0), 50)
    result["RSI_14"] = rsi

    ema_12 = close.ewm(span=12, adjust=False).mean()
    ema_26 = close.ewm(span=26, adjust=False).mean()
    result["MACD"] = ema_12 - ema_26
    result["MACD_SIGNAL"] = result["MACD"].ewm(
        span=9, adjust=False
    ).mean()
    result["MACD_HIST"] = result["MACD"] - result["MACD_SIGNAL"]

    if "Volume" in result.columns:
        volume = pd.to_numeric(result["Volume"], errors="coerce")
        # Compare the current bar with the preceding 20 completed bars.
        result["VOLUME_AVG_20"] = volume.shift(1).rolling(20).mean()
        result["RELATIVE_VOLUME"] = volume / result["VOLUME_AVG_20"].replace(
            0, float("nan")
        )

    if "High" in result.columns and "Low" in result.columns:
        high = pd.to_numeric(result["High"], errors="coerce")
        low = pd.to_numeric(result["Low"], errors="coerce")
        previous_close = close.shift(1)
        true_range = pd.concat(
            [
                high - low,
                (high - previous_close).abs(),
                (low - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        # Wilder ATR smoothing, consistent with the intraday engine.
        result["ATR_14"] = true_range.ewm(
            alpha=1 / 14, adjust=False, min_periods=14
        ).mean()
        result["PRIOR_20_HIGH"] = high.shift(1).rolling(20).max()
        result["PRIOR_20_LOW"] = low.shift(1).rolling(20).min()

    return result
