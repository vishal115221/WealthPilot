"""Intraday indicator calculations and explainable research signals."""

import pandas as pd

from data.providers.base import validate_candles


def add_intraday_indicators(frame: pd.DataFrame) -> pd.DataFrame:
    """Add session VWAP, RSI, MACD, ATR, relative volume and breakout levels."""
    data = validate_candles(frame)
    result = data.copy()
    close = result["Close"]
    high = result["High"]
    low = result["Low"]
    volume = result["Volume"]

    typical_price = (high + low + close) / 3.0
    # Session boundaries follow the NSE exchange timezone, not UTC midnight.
    session_dates = pd.Index(
        result.index.tz_convert("Asia/Kolkata").date
        if result.index.tz is not None else result.index.date
    )
    cumulative_pv = (typical_price * volume).groupby(session_dates).cumsum()
    cumulative_volume = volume.groupby(session_dates).cumsum()
    result["VWAP"] = cumulative_pv / cumulative_volume.replace(0, float("nan"))

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    relative_strength = gain / loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + relative_strength))
    rsi = rsi.mask((loss == 0) & (gain > 0), 100)
    rsi = rsi.mask((loss == 0) & (gain == 0), 50)
    result["RSI_14"] = rsi

    ema_fast = close.ewm(span=12, adjust=False).mean()
    ema_slow = close.ewm(span=26, adjust=False).mean()
    result["MACD"] = ema_fast - ema_slow
    result["MACD_SIGNAL"] = result["MACD"].ewm(span=9, adjust=False).mean()
    result["MACD_HIST"] = result["MACD"] - result["MACD_SIGNAL"]

    previous_close = close.shift(1)
    true_range = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    result["ATR_14"] = true_range.ewm(
        alpha=1 / 14, adjust=False, min_periods=14
    ).mean()

    # Compare each bar with the previous 20 bars, excluding the current bar.
    result["RELATIVE_VOLUME"] = volume / volume.shift(1).rolling(20).mean().replace(
        0, float("nan")
    )
    result["PRIOR_20_HIGH"] = high.shift(1).rolling(20).max()
    result["PRIOR_20_LOW"] = low.shift(1).rolling(20).min()
    result["ABOVE_VWAP"] = result["Close"] > result["VWAP"]
    return result


def classify_intraday_setup(frame: pd.DataFrame) -> dict:
    """Return an explainable latest-bar setup; not a price prediction."""
    data = add_intraday_indicators(frame)
    latest = data.iloc[-1]
    required = ["VWAP", "RSI_14", "MACD_HIST", "RELATIVE_VOLUME"]
    if any(pd.isna(latest.get(column)) for column in required):
        raise ValueError("Not enough intraday candles to calculate all indicators.")

    close = float(latest["Close"])
    vwap = float(latest["VWAP"])
    rsi = float(latest["RSI_14"])
    macd_hist = float(latest["MACD_HIST"])
    relative_volume = float(latest["RELATIVE_VOLUME"])
    prior_high = latest.get("PRIOR_20_HIGH")
    prior_low = latest.get("PRIOR_20_LOW")

    checks = {
        "above_vwap": close > vwap,
        "rsi_bullish": 50 <= rsi <= 70,
        "macd_bullish": macd_hist > 0,
        "relative_volume": relative_volume >= 1.5,
        "breakout": pd.notna(prior_high) and close > float(prior_high),
    }
    bullish_points = sum(checks.values())
    bearish_checks = {
        "below_vwap": close < vwap,
        "rsi_bearish": rsi < 50,
        "macd_bearish": macd_hist < 0,
        "relative_volume": relative_volume >= 1.5,
        "breakdown": pd.notna(prior_low) and close < float(prior_low),
    }
    bearish_points = sum(bearish_checks.values())

    if bullish_points >= 4:
        signal = "BULLISH_SETUP"
    elif bearish_points >= 4:
        signal = "BEARISH_SETUP"
    else:
        signal = "NO_CLEAR_SETUP"

    return {
        "signal": signal,
        "bullish_points": bullish_points,
        "bearish_points": bearish_points,
        "close": close,
        "vwap": vwap,
        "rsi14": rsi,
        "macd_hist": macd_hist,
        "relative_volume": relative_volume,
        "atr14": (
            float(latest["ATR_14"]) if pd.notna(latest["ATR_14"]) else None
        ),
        "latest_high": float(latest["High"]),
        "latest_low": float(latest["Low"]),
        "prior_20_high": float(prior_high) if pd.notna(prior_high) else None,
        "prior_20_low": float(prior_low) if pd.notna(prior_low) else None,
        "checks": checks if signal != "BEARISH_SETUP" else bearish_checks,
        "timestamp": data.index[-1].isoformat(),
        "warning": "Research signal only; not a probability or trade instruction.",
    }
