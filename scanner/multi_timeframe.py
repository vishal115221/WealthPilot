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


def classify_daily_trend(frame: pd.DataFrame) -> dict:
    """Classify broad daily trend from completed daily candles using SMA20/SMA50."""
    data = validate_candles(frame)
    if len(data) < 50:
        raise ValueError("Daily trend needs at least 50 valid daily candles.")

    close = data["Close"]
    sma20 = close.rolling(20, min_periods=20).mean()
    sma50 = close.rolling(50, min_periods=50).mean()
    latest_close = float(close.iloc[-1])
    latest_sma20 = float(sma20.iloc[-1])
    latest_sma50 = float(sma50.iloc[-1])

    if latest_close > latest_sma20 > latest_sma50:
        direction = "BULLISH"
        signal = "BULLISH_DAILY_TREND"
    elif latest_close < latest_sma20 < latest_sma50:
        direction = "BEARISH"
        signal = "BEARISH_DAILY_TREND"
    else:
        direction = "NEUTRAL"
        signal = "NO_CLEAR_DAILY_TREND"

    return {
        "signal": signal,
        "direction": direction,
        "close": latest_close,
        "sma20": latest_sma20,
        "sma50": latest_sma50,
        "as_of": data.index[-1],
        "method": "Close vs SMA20 and SMA50 alignment",
    }


def combine_three_timeframes(daily: dict, fifteen_minute: dict, five_minute: dict) -> dict:
    """Apply daily context, 15-minute confirmation and 5-minute setup hierarchy."""
    daily_direction = daily["direction"]
    fifteen_direction = _direction(fifteen_minute["signal"])
    five_direction = _direction(five_minute["signal"])

    if daily_direction == "NEUTRAL":
        overall = "DAILY_TREND_UNCONFIRMED"
        explanation = "Daily price is not aligned above/below both SMA20 and SMA50."
    elif daily_direction != fifteen_direction and fifteen_direction != "NEUTRAL":
        overall = "DAILY_15M_CONFLICT"
        explanation = "The daily trend and 15-minute direction conflict."
    elif fifteen_direction == "NEUTRAL":
        overall = "15M_NOT_CONFIRMED"
        explanation = "Daily trend exists, but the 15-minute signal has no clear direction."
    elif daily_direction == fifteen_direction and five_direction == daily_direction:
        overall = f"{daily_direction}_ALIGNMENT"
        explanation = "Daily, 15-minute and 5-minute research directions agree."
    elif daily_direction == fifteen_direction and five_direction == "NEUTRAL":
        overall = "5M_SETUP_UNCONFIRMED"
        explanation = "Daily and 15-minute directions agree; 5-minute setup is not clear."
    else:
        overall = "5M_COUNTER_TREND"
        explanation = "Daily and 15-minute directions agree, but 5-minute points the other way."

    return {
        "overall": overall,
        "explanation": explanation,
        "daily": daily,
        "timeframes": {"5-minute": five_minute, "15-minute": fifteen_minute},
        "warning": (
            "Research context only. Trend alignment is not a probability, "
            "price prediction, or trade instruction."
        ),
    }
