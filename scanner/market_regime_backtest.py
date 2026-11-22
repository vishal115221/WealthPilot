"""Historical, look-ahead-safe evaluation of market-regime labels.

This evaluates what the market did AFTER each regime observation. It does not
simulate a trading strategy, assume fills, or represent investable returns.
"""
from config.capabilities import require_capability
from __future__ import annotations

import math
import pandas as pd

from scanner.market_regime import classify_market_regime


def evaluate_market_regime_history(
    frame: pd.DataFrame,
    *,
    forward_horizons: tuple[int, ...] = (5, 20),
    minimum_history: int = 60,
    volatility_lookback: int = 100,
) -> dict:
    """Measure forward market outcomes after each historical regime label.

    At timestamp t, the classifier sees only candles through t. Forward
    returns begin at t's close and end h sessions later. Rows without a full
    forward horizon are excluded from outcome summaries.
    """
    require_capability("research.backtesting")
    if not isinstance(forward_horizons, tuple) or not forward_horizons:
        raise ValueError("forward_horizons must be a non-empty tuple.")
    if any(not isinstance(h, int) or h <= 0 for h in forward_horizons):
        raise ValueError("Every forward horizon must be a positive integer.")
    if len(set(forward_horizons)) != len(forward_horizons):
        raise ValueError("forward_horizons cannot contain duplicates.")

    if not isinstance(frame, pd.DataFrame):
        raise TypeError("frame must be a pandas DataFrame.")
    from data.providers.base import validate_candles
    data = validate_candles(frame)
    close = data["Close"].astype(float)
    observations = []

    first_label_index = max(minimum_history - 1, 0)
    last_index = len(data) - 1
    for position in range(first_label_index, last_index + 1):
        history = data.iloc[: position + 1]
        label = classify_market_regime(
            history,
            minimum_history=minimum_history,
            volatility_lookback=volatility_lookback,
        )
        row = {
            "date": data.index[position],
            "regime": label["regime"],
            "entry_permission": label["entry_permission"],
            "close": float(close.iloc[position]),
        }
        for horizon in forward_horizons:
            future_position = position + horizon
            if future_position <= last_index:
                future_return = (
                    float(close.iloc[future_position]) / float(close.iloc[position]) - 1.0
                ) * 100.0
                row[f"forward_return_{horizon}d_pct"] = future_return
            else:
                row[f"forward_return_{horizon}d_pct"] = math.nan
        observations.append(row)

    detail = pd.DataFrame(observations)
    summaries = []
    for regime, group in detail.groupby("regime", sort=True):
        summary = {"regime": regime, "observations": int(len(group))}
        for horizon in forward_horizons:
            column = f"forward_return_{horizon}d_pct"
            values = group[column].dropna()
            summary[f"valid_{horizon}d_observations"] = int(len(values))
            summary[f"mean_{horizon}d_return_pct"] = (
                round(float(values.mean()), 4) if len(values) else None
            )
            summary[f"median_{horizon}d_return_pct"] = (
                round(float(values.median()), 4) if len(values) else None
            )
            summary[f"positive_{horizon}d_rate_pct"] = (
                round(float((values > 0).mean() * 100), 2) if len(values) else None
            )
        summaries.append(summary)

    return {
        "observations": detail,
        "summary": pd.DataFrame(summaries),
        "benchmark_buy_and_hold_return_pct": round(
            (float(close.iloc[-1]) / float(close.iloc[0]) - 1.0) * 100.0, 4
        ),
        "start_date": data.index[0],
        "end_date": data.index[-1],
        "label_start_date": detail["date"].iloc[0] if not detail.empty else None,
        "forward_horizons_sessions": list(forward_horizons),
        "classification_method": "Expanding historical window; each label uses data through its own date only",
        "interpretation": (
            "Descriptive forward-market analysis, not strategy backtest or proof "
            "of profitability. Regime labels are not trade signals."
        ),
        "research_only": True,
    }
