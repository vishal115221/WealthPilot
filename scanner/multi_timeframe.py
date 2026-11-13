"""Multi-timeframe technical context for intraday research."""

from __future__ import annotations

import pandas as pd

from data.providers.base import validate_candles
from scanner.intraday import classify_intraday_setup


def resample_intraday_candles(
    frame: pd.DataFrame,
    *,
    interval: str = "15min",
    source_interval_minutes: int = 5,
) -> pd.DataFrame:
    """Aggregate complete intraday bars without crossing IST sessions."""
    if interval != "15min" or source_interval_minutes != 5:
        raise ValueError("Only 5-minute to 15-minute aggregation is supported.")

    data = validate_candles(frame).tz_convert("Asia/Kolkata")
    pieces = []
    for _, session in data.groupby(data.index.date, sort=True):
        session = session.copy()
        aggregated = session.resample(
            interval,
            origin="start_day",
            offset="9h15min",
            label="left",
            closed="left",
        ).agg(
            {
                "Open": "first",
                "High": "max",
                "Low": "min",
                "Close": "last",
                "Volume": "sum",
            }
        )
        counts = session["Close"].resample(
            interval,
            origin="start_day",
            offset="9h15min",
            label="left",
            closed="left",
        ).count()
        # Do not classify a partially formed 15-minute candle as complete.
        aggregated = aggregated.loc[counts == 3].dropna()
        if not aggregated.empty:
            pieces.append(aggregated)

    if not pieces:
        raise ValueError("Not enough complete 5-minute candles to form 15-minute bars.")

    result = pd.concat(pieces).sort_index()
    result.index = result.index.tz_convert("UTC")
    result.index.name = "Date"
    return result


def _direction(signal: str) -> str:
    if signal == "BULLISH_SETUP":
        return "BULLISH"
    if signal == "BEARISH_SETUP":
        return "BEARISH"
    return "NEUTRAL"


def build_multi_timeframe_summary(frame: pd.DataFrame) -> dict:
    """Compare 5-minute and completed 15-minute signals without forcing agreement."""
    five_minute = classify_intraday_setup(frame)
    fifteen_minute_frame = resample_intraday_candles(frame)
    fifteen_minute = classify_intraday_setup(fifteen_minute_frame)

    five_direction = _direction(five_minute["signal"])
    fifteen_direction = _direction(fifteen_minute["signal"])

    if five_direction == fifteen_direction == "BULLISH":
        overall = "BULLISH_ALIGNMENT"
        explanation = "Both 5-minute and 15-minute research signals are bullish."
    elif five_direction == fifteen_direction == "BEARISH":
        overall = "BEARISH_ALIGNMENT"
        explanation = "Both 5-minute and 15-minute research signals are bearish."
    elif "NEUTRAL" in {five_direction, fifteen_direction}:
        overall = "MIXED_OR_UNCONFIRMED"
        explanation = "At least one timeframe has no clear directional setup."
    else:
        overall = "TIMEFRAME_CONFLICT"
        explanation = "The 5-minute and 15-minute signals point in opposite directions."

    return {
        "overall": overall,
        "explanation": explanation,
        "timeframes": {
            "5-minute": five_minute,
            "15-minute": fifteen_minute,
        },
        "warning": (
            "Research context only. Timeframe agreement is not a probability, "
            "price prediction, or trade instruction."
        ),
    }
