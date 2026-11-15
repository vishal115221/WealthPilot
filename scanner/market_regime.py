"""Deterministic daily market-regime classification for research.

Only completed daily candles may be supplied. This module describes the
market environment; it does not generate orders, alter risk limits, or
approve a strategy for live trading.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data.providers.base import validate_candles


REGIMES = {
    "BULL_TREND",
    "BEAR_TREND",
    "SIDEWAYS",
    "HIGH_VOLATILITY",
    "TRANSITION",
    "NO_TRADE",
}


def classify_market_regime(
    frame: pd.DataFrame,
    *,
    volatility_lookback: int = 100,
    volatility_percentile: float = 0.90,
    minimum_history: int = 60,
) -> dict:
    """Classify the latest completed daily market regime.

    Volatility is ATR(14) / close, ranked against prior observations in the
    supplied history. High volatility takes precedence over directional
    labels. A short or unreliable history returns NO_TRADE.

    The caller is responsible for passing completed daily candles only.
    """
    if not isinstance(volatility_lookback, int) or volatility_lookback < 20:
        raise ValueError("volatility_lookback must be an integer >= 20.")
    if not 0.5 <= float(volatility_percentile) <= 1.0:
        raise ValueError("volatility_percentile must be between 0.5 and 1.0.")
    if not isinstance(minimum_history, int) or minimum_history < 50:
        raise ValueError("minimum_history must be an integer >= 50.")

    data = validate_candles(frame)
    if len(data) < minimum_history:
        return _no_trade(data, "INSUFFICIENT_HISTORY")

    close = data["Close"].astype(float)
    high = data["High"].astype(float)
    low = data["Low"].astype(float)

    previous_close = close.shift(1)
    true_range = pd.concat(
        [high - low, (high - previous_close).abs(), (low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    atr = true_range.rolling(14, min_periods=14).mean()
    atr_pct = atr / close

    sma20 = close.rolling(20, min_periods=20).mean()
    sma50 = close.rolling(50, min_periods=50).mean()
    # Compare the latest SMA20 with its value five completed sessions earlier.
    slope = (sma20.iloc[-1] / sma20.iloc[-6] - 1.0) if pd.notna(sma20.iloc[-6]) else np.nan

    latest_vol = float(atr_pct.iloc[-1]) if pd.notna(atr_pct.iloc[-1]) else np.nan
    vol_history = atr_pct.dropna().iloc[-(volatility_lookback + 1):-1]
    if not np.isfinite(latest_vol) or len(vol_history) < min(20, volatility_lookback):
        return _no_trade(data, "INSUFFICIENT_VOLATILITY_HISTORY")

    vol_threshold = float(vol_history.quantile(volatility_percentile))
    vol_rank = float((vol_history <= latest_vol).mean())
    latest_close = float(close.iloc[-1])
    latest_sma20 = float(sma20.iloc[-1])
    latest_sma50 = float(sma50.iloc[-1])

    # Require a material breach, not a tiny percentile overshoot caused by
    # normal trend drift or rounding. This buffer is a noise filter, not a
    # claim that the chosen threshold is an optimised trading parameter.
    high_volatility_trigger = vol_threshold * 1.10
    if latest_vol > high_volatility_trigger:
        regime = "HIGH_VOLATILITY"
        reason = (
            "ATR as a percentage of price is more than 10% above its "
            "historical percentile threshold."
        )
    elif latest_close > latest_sma20 > latest_sma50 and slope > 0:
        regime = "BULL_TREND"
        reason = "Close is above rising SMA20, and SMA20 is above SMA50."
    elif latest_close < latest_sma20 < latest_sma50 and slope < 0:
        regime = "BEAR_TREND"
        reason = "Close is below falling SMA20, and SMA20 is below SMA50."
    elif abs(slope) <= 0.002 and abs(latest_close / latest_sma50 - 1.0) <= 0.03:
        regime = "SIDEWAYS"
        reason = "SMA20 slope is flat and price remains near SMA50."
    else:
        regime = "TRANSITION"
        reason = "Trend and moving-average conditions are mixed."

    return {
        "regime": regime,
        "entry_permission": regime == "BULL_TREND",
        "capital_posture": {
            "BULL_TREND": "SELECTIVE_LONGS",
            "BEAR_TREND": "CASH_PREFERRED",
            "SIDEWAYS": "REDUCED_OR_NO_NEW_ENTRIES",
            "HIGH_VOLATILITY": "NO_NEW_ENTRIES_PENDING_REVIEW",
            "TRANSITION": "WAIT_FOR_CONFIRMATION",
        }[regime],
        "reason": reason,
        "as_of": data.index[-1],
        "close": round(latest_close, 4),
        "sma20": round(latest_sma20, 4),
        "sma50": round(latest_sma50, 4),
        "sma20_slope_5_sessions_pct": round(float(slope) * 100, 4),
        "atr14_pct": round(latest_vol * 100, 4),
        "historical_volatility_threshold_pct": round(vol_threshold * 100, 4),
        "high_volatility_trigger_pct": round(high_volatility_trigger * 100, 4),
        "volatility_rank_in_lookback": round(vol_rank, 4),
        "history_bars": len(data),
        "method": "SMA20/SMA50 trend alignment plus ATR14 percentile",
        "research_only": True,
        "warning": (
            "Research classification only. It is not a forecast or trade instruction. "
            "NO_TRADE and central risk controls remain authoritative."
        ),
    }


def _no_trade(data: pd.DataFrame, reason_code: str) -> dict:
    return {
        "regime": "NO_TRADE",
        "entry_permission": False,
        "capital_posture": "CASH_PREFERRED",
        "reason": reason_code,
        "as_of": data.index[-1] if not data.empty else None,
        "history_bars": len(data),
        "research_only": True,
        "warning": "Insufficient reliable data. Do not infer a market regime.",
    }
