"""Deterministic OHLCV candle and market-structure research analysis.

This module is deliberately provider-neutral. It calculates observable candle
facts; it does not predict prices or produce executable trading instructions.
"""
from __future__ import annotations

from math import isfinite
from typing import Any

import pandas as pd


_REQUIRED = ("Open", "High", "Low", "Close")
_OPTIONAL = ("Volume",)
_MAX_CANDLES = 500


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if isfinite(result) else None


def _iso_timestamp(value: Any) -> str:
    try:
        stamp = pd.Timestamp(value)
        if pd.isna(stamp):
            return str(value)
        return stamp.isoformat()
    except (TypeError, ValueError, OverflowError):
        return str(value)


def _prepare_frame(frame: pd.DataFrame, max_candles: int) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("OHLCV input must be a pandas DataFrame.")
    if frame.empty:
        raise ValueError("OHLCV input is empty.")
    if isinstance(max_candles, bool) or not isinstance(max_candles, int):
        raise TypeError("max_candles must be an integer.")
    if not 2 <= max_candles <= _MAX_CANDLES:
        raise ValueError(f"max_candles must be between 2 and {_MAX_CANDLES}.")

    data = frame.copy()
    data.columns = [str(column).strip().title() for column in data.columns]
    missing = [column for column in _REQUIRED if column not in data.columns]
    if missing:
        raise ValueError(f"Missing required OHLC columns: {missing}.")

    for column in (*_REQUIRED, *_OPTIONAL):
        if column in data.columns:
            data[column] = pd.to_numeric(data[column], errors="coerce")

    data = data.dropna(subset=list(_REQUIRED)).sort_index()
    if data.empty:
        raise ValueError("No valid OHLC candles remain after validation.")
    data = data[~data.index.duplicated(keep="last")].tail(max_candles)

    valid = (
        (data["High"] >= data[["Open", "Close", "Low"]].max(axis=1))
        & (data["Low"] <= data[["Open", "Close", "High"]].min(axis=1))
        & (data[["Open", "High", "Low", "Close"]] > 0).all(axis=1)
    )
    data = data.loc[valid].copy()
    if len(data) < 2:
        raise ValueError("At least two valid OHLC candles are required.")
    if "Volume" in data.columns:
        data["Volume"] = data["Volume"].where(data["Volume"] >= 0)
    return data


def _candle_facts(previous: pd.Series, latest: pd.Series) -> dict:
    open_price = float(latest["Open"])
    high = float(latest["High"])
    low = float(latest["Low"])
    close = float(latest["Close"])
    candle_range = high - low
    body = abs(close - open_price)
    upper_wick = high - max(open_price, close)
    lower_wick = min(open_price, close) - low
    body_ratio = body / candle_range if candle_range > 0 else 0.0
    upper_ratio = upper_wick / candle_range if candle_range > 0 else 0.0
    lower_ratio = lower_wick / candle_range if candle_range > 0 else 0.0

    patterns = []
    previous_open = float(previous["Open"])
    previous_close = float(previous["Close"])
    previous_body_low = min(previous_open, previous_close)
    previous_body_high = max(previous_open, previous_close)
    current_body_low = min(open_price, close)
    current_body_high = max(open_price, close)

    if candle_range > 0 and body_ratio <= 0.10:
        patterns.append("DOJI")
    if candle_range > 0 and lower_ratio >= 0.60 and body_ratio <= 0.35 and upper_ratio <= 0.15:
        patterns.append("HAMMER_SHAPED")
    if candle_range > 0 and upper_ratio >= 0.60 and body_ratio <= 0.35 and lower_ratio <= 0.15:
        patterns.append("SHOOTING_STAR_SHAPED")
    if (
        previous_close < previous_open
        and close > open_price
        and current_body_low <= previous_body_low
        and current_body_high >= previous_body_high
    ):
        patterns.append("BULLISH_ENGULFING")
    if (
        previous_close > previous_open
        and close < open_price
        and current_body_low <= previous_body_low
        and current_body_high >= previous_body_high
    ):
        patterns.append("BEARISH_ENGULFING")

    direction = "BULLISH_CANDLE" if close > open_price else (
        "BEARISH_CANDLE" if close < open_price else "NEUTRAL_CANDLE"
    )
    return {
        "timestamp": _iso_timestamp(latest.name),
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "range": candle_range,
        "body": body,
        "body_to_range": round(body_ratio, 4),
        "upper_wick_to_range": round(upper_ratio, 4),
        "lower_wick_to_range": round(lower_ratio, 4),
        "direction": direction,
        "patterns": patterns,
    }


def _market_structure(data: pd.DataFrame) -> dict:
    """Use confirmed local pivots; the final candle is not treated as a pivot."""
    highs = data["High"].astype(float)
    lows = data["Low"].astype(float)
    pivot_highs = []
    pivot_lows = []
    # A pivot needs one candle on each side, so it is only confirmed after
    # the following candle has closed.
    for index in range(1, len(data) - 1):
        if highs.iloc[index] > highs.iloc[index - 1] and highs.iloc[index] >= highs.iloc[index + 1]:
            pivot_highs.append((data.index[index], float(highs.iloc[index])))
        if lows.iloc[index] < lows.iloc[index - 1] and lows.iloc[index] <= lows.iloc[index + 1]:
            pivot_lows.append((data.index[index], float(lows.iloc[index])))

    def sequence(values):
        return [price for _, price in values[-3:]]

    recent_highs = sequence(pivot_highs)
    recent_lows = sequence(pivot_lows)
    higher_highs = len(recent_highs) >= 2 and recent_highs[-1] > recent_highs[-2]
    lower_highs = len(recent_highs) >= 2 and recent_highs[-1] < recent_highs[-2]
    higher_lows = len(recent_lows) >= 2 and recent_lows[-1] > recent_lows[-2]
    lower_lows = len(recent_lows) >= 2 and recent_lows[-1] < recent_lows[-2]

    if higher_highs and higher_lows:
        structure = "UPTREND_STRUCTURE"
    elif lower_highs and lower_lows:
        structure = "DOWNTREND_STRUCTURE"
    elif recent_highs and recent_lows:
        structure = "MIXED_OR_RANGE_BOUND"
    else:
        structure = "INSUFFICIENT_SWING_POINTS"

    last_close = float(data["Close"].iloc[-1])
    supports = [price for _, price in pivot_lows if price <= last_close]
    resistances = [price for _, price in pivot_highs if price >= last_close]
    return {
        "classification": structure,
        "higher_highs": higher_highs,
        "higher_lows": higher_lows,
        "lower_highs": lower_highs,
        "lower_lows": lower_lows,
        "recent_pivot_highs": recent_highs,
        "recent_pivot_lows": recent_lows,
        "nearest_confirmed_support": max(supports) if supports else None,
        "nearest_confirmed_resistance": min(resistances) if resistances else None,
        "pivot_method": "One candle on each side; confirmed pivots only",
    }


def analyze_ohlcv(
    frame: pd.DataFrame,
    *,
    symbol: str = "UNKNOWN",
    timeframe: str = "UNSPECIFIED",
    max_candles: int = 250,
) -> dict:
    """Return bounded, JSON-safe candle facts and market-structure evidence."""
    data = _prepare_frame(frame, max_candles)
    previous = data.iloc[-2]
    latest = data.iloc[-1]
    candle = _candle_facts(previous, latest)

    ranges = (data["High"] - data["Low"]).astype(float)
    true_ranges = pd.concat(
        [
            ranges,
            (data["High"] - data["Close"].shift(1)).abs(),
            (data["Low"] - data["Close"].shift(1)).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr14 = _number(true_ranges.tail(14).mean()) if len(data) >= 14 else None

    volume_context = {"available": False}
    if "Volume" in data.columns:
        volumes = data["Volume"].dropna()
        current_volume = _number(latest.get("Volume"))
        baseline = _number(volumes.iloc[:-1].tail(20).mean()) if len(volumes) > 1 else None
        volume_context = {
            "available": current_volume is not None,
            "current": current_volume,
            "prior_20_bar_average": baseline,
            "relative_volume": (
                round(current_volume / baseline, 4)
                if current_volume is not None and baseline is not None and baseline > 0
                else None
            ),
            "note": "Volume is compared with preceding bars; it is not proof of buying or selling intent.",
        }

    close = float(latest["Close"])
    sma20 = _number(data["Close"].tail(20).mean()) if len(data) >= 20 else None
    sma50 = _number(data["Close"].tail(50).mean()) if len(data) >= 50 else None
    trend_context = {
        "close_vs_sma20": (
            "ABOVE" if sma20 is not None and close > sma20 else
            "BELOW" if sma20 is not None and close < sma20 else
            "UNAVAILABLE"
        ),
        "close_vs_sma50": (
            "ABOVE" if sma50 is not None and close > sma50 else
            "BELOW" if sma50 is not None and close < sma50 else
            "UNAVAILABLE"
        ),
        "sma20": sma20,
        "sma50": sma50,
    }

    return {
        "context_type": "OHLCV_CANDLE_RESEARCH",
        "symbol": str(symbol).strip().upper() or "UNKNOWN",
        "timeframe": str(timeframe).strip().upper() or "UNSPECIFIED",
        "candle_count": len(data),
        "first_candle_at": _iso_timestamp(data.index[0]),
        "latest_candle": candle,
        "market_structure": _market_structure(data),
        "trend_context": trend_context,
        "volatility": {
            "atr14_simple_average_true_range": atr14,
            "latest_range": candle["range"],
        },
        "volume_context": volume_context,
        "data_quality": {
            "invalid_rows_removed": int(len(frame) - len(data)),
            "source_timestamp_is_candle_timestamp": True,
            "live_data_verified": False,
        },
        "research_only": True,
        "execution_authority": False,
        "risk_override_authority": False,
        "limitations": [
            "Candle patterns are descriptive and are not reliable predictions by themselves.",
            "The latest candle may still be forming unless the data provider confirms it is complete.",
            "Pivot levels are confirmed only after a subsequent candle; they can lag turning points.",
        ],
    }
