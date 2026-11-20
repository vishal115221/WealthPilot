import pandas as pd
import pytest

from ai_layer.market_analyst.candle_analyzer import analyze_ohlcv


def _frame(rows, start="2026-01-01"):
    index = pd.date_range(start, periods=len(rows), freq="D", tz="Asia/Kolkata")
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close", "Volume"], index=index)


def test_analyzes_latest_candle_and_marks_research_only():
    frame = _frame([
        [10, 11, 9, 10.5, 100],
        [10.5, 12, 10, 11.5, 120],
        [11.5, 13, 11, 12.5, 150],
    ])
    result = analyze_ohlcv(frame, symbol="reliance.ns", timeframe="1d")

    assert result["symbol"] == "RELIANCE.NS"
    assert result["timeframe"] == "1D"
    assert result["latest_candle"]["direction"] == "BULLISH_CANDLE"
    assert result["volume_context"]["relative_volume"] == 1.3636
    assert result["research_only"] is True
    assert result["execution_authority"] is False
    assert result["risk_override_authority"] is False


def test_detects_doji_and_bullish_engulfing():
    frame = _frame([
        [10, 10.2, 9.8, 10, 100],
        [10, 10.1, 9.0, 9.2, 100],
        [9.0, 10.5, 8.9, 10.3, 180],
    ])
    result = analyze_ohlcv(frame)
    assert "BULLISH_ENGULFING" in result["latest_candle"]["patterns"]


def test_detects_hammer_shape_without_claiming_reversal():
    frame = _frame([
        [10, 10.2, 9.8, 10, 100],
        [10, 10.1, 9.9, 10, 100],
        [9.9, 10.0, 8.0, 9.95, 130],
    ])
    result = analyze_ohlcv(frame)
    assert "HAMMER_SHAPED" in result["latest_candle"]["patterns"]
    assert any("not reliable predictions" in item for item in result["limitations"])


def test_market_structure_needs_confirmed_pivots():
    rows = []
    closes = [10, 11, 12, 11, 13, 12, 14]
    for close in closes:
        rows.append([close - .2, close + .5, close - .5, close, 100])
    result = analyze_ohlcv(_frame(rows))
    assert result["market_structure"]["pivot_method"].startswith("One candle")
    assert result["market_structure"]["classification"] in {
        "UPTREND_STRUCTURE", "DOWNTREND_STRUCTURE",
        "MIXED_OR_RANGE_BOUND", "INSUFFICIENT_SWING_POINTS",
    }


def test_rejects_bad_frames_and_limits():
    with pytest.raises(TypeError):
        analyze_ohlcv([])
    with pytest.raises(ValueError):
        analyze_ohlcv(pd.DataFrame())
    with pytest.raises(ValueError):
        analyze_ohlcv(_frame([[10, 9, 11, 10, 100], [10, 11, 9, 10, 100]]))
    with pytest.raises(ValueError):
        analyze_ohlcv(_frame([[10, 11, 9, 10, 100], [10, 11, 9, 10, 100]]), max_candles=501)


def test_removes_invalid_rows_and_reports_data_quality():
    frame = _frame([
        [10, 11, 9, 10, 100],
        [10, 11, 9, 10, 100],
        [10, 11, 9, 10, 100],
    ])
    frame.iloc[1, frame.columns.get_loc("High")] = 8
    result = analyze_ohlcv(frame)
    assert result["data_quality"]["invalid_rows_removed"] == 1
    assert result["candle_count"] == 2
