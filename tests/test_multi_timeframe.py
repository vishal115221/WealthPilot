import pandas as pd
import pytest

from scanner.multi_timeframe import (
    build_multi_timeframe_summary,
    resample_intraday_candles,
    classify_daily_trend,
    combine_three_timeframes,
)


def make_frame(days=2, bars_per_day=75):
    frames = []
    for day in range(days):
        index = pd.date_range(
            f"2026-11-{12 + day} 03:45",
            periods=bars_per_day,
            freq="5min",
            tz="UTC",
        )
        close = [100 + i * 0.1 + day for i in range(bars_per_day)]
        frames.append(pd.DataFrame({
            "Open": [v - 0.05 for v in close],
            "High": [v + 0.2 for v in close],
            "Low": [v - 0.2 for v in close],
            "Close": close,
            "Volume": [1000 + i for i in range(bars_per_day)],
        }, index=index))
    return pd.concat(frames)


def test_resample_creates_complete_15_minute_bars_per_session():
    result = resample_intraday_candles(make_frame(days=1, bars_per_day=75))
    assert len(result) == 25
    assert str(result.index.tz) == "UTC"
    assert result.index[0].tz_convert("Asia/Kolkata").strftime("%H:%M") == "09:15"


def test_resample_does_not_create_bars_across_sessions():
    result = resample_intraday_candles(make_frame(days=2, bars_per_day=75))
    local_dates = result.index.tz_convert("Asia/Kolkata").date
    assert len(result) == 50
    assert len(set(local_dates)) == 2


def test_resample_discards_incomplete_last_15_minute_bar():
    frame = make_frame(days=1, bars_per_day=74)
    result = resample_intraday_candles(frame)
    assert len(result) == 24


def test_multi_timeframe_summary_reports_both_timeframes():
    result = build_multi_timeframe_summary(make_frame(days=2))
    assert set(result["timeframes"]) == {"5-minute", "15-minute"}
    assert result["overall"] in {
        "BULLISH_ALIGNMENT", "BEARISH_ALIGNMENT",
        "MIXED_OR_UNCONFIRMED", "TIMEFRAME_CONFLICT",
    }
    assert "not a probability" in result["warning"]


def test_resample_rejects_unsupported_interval():
    with pytest.raises(ValueError, match="Only 5-minute"):
        resample_intraday_candles(make_frame(), interval="30min")


def make_daily_frame(days=80, trend=1.0):
    index = pd.date_range("2026-07-01", periods=days, freq="B", tz="UTC")
    close = [100 + trend * i for i in range(days)]
    return pd.DataFrame({
        "Open": [value - 0.2 for value in close],
        "High": [value + 0.5 for value in close],
        "Low": [value - 0.5 for value in close],
        "Close": close,
        "Volume": [100_000] * days,
    }, index=index)


def test_daily_trend_uses_sma20_and_sma50_alignment():
    result = classify_daily_trend(make_daily_frame())
    assert result["direction"] == "BULLISH"
    assert result["close"] > result["sma20"] > result["sma50"]


def test_daily_trend_requires_at_least_50_daily_candles():
    with pytest.raises(ValueError, match="at least 50"):
        classify_daily_trend(make_daily_frame(days=49))


def test_three_timeframe_alignment_preserves_daily_context():
    daily = classify_daily_trend(make_daily_frame())
    bullish = {"signal": "BULLISH_SETUP"}
    result = combine_three_timeframes(daily, bullish, bullish)
    assert result["overall"] == "BULLISH_ALIGNMENT"
    assert result["daily"]["direction"] == "BULLISH"
    assert "not a probability" in result["warning"]


def test_three_timeframe_conflict_is_not_forced_into_alignment():
    daily = classify_daily_trend(make_daily_frame())
    bearish = {"signal": "BEARISH_SETUP"}
    result = combine_three_timeframes(daily, bearish, bearish)
    assert result["overall"] == "DAILY_15M_CONFLICT"
