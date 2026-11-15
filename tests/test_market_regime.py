import numpy as np
import pandas as pd
import pytest

from scanner.market_regime import classify_market_regime


def _history(trend="up", periods=140):
    index = pd.bdate_range("2024-01-01", periods=periods, tz="UTC")
    if trend == "up":
        close = np.linspace(100, 180, periods)
    elif trend == "down":
        close = np.linspace(180, 100, periods)
    else:
        close = 140 + np.sin(np.arange(periods) / 3) * 0.25
    close = pd.Series(close, index=index)
    return pd.DataFrame({
        "Open": close * 0.999,
        "High": close * 1.01,
        "Low": close * 0.99,
        "Close": close,
        "Volume": 100000,
    }, index=index)


def test_classifies_bull_trend_from_rising_aligned_averages():
    result = classify_market_regime(_history("up"))
    assert result["regime"] == "BULL_TREND"
    assert result["entry_permission"] is True
    assert result["research_only"] is True


def test_classifies_bear_trend_and_prefers_cash():
    result = classify_market_regime(_history("down"))
    assert result["regime"] == "BEAR_TREND"
    assert result["entry_permission"] is False
    assert result["capital_posture"] == "CASH_PREFERRED"


def test_short_history_returns_no_trade():
    result = classify_market_regime(_history("up", periods=30))
    assert result["regime"] == "NO_TRADE"
    assert result["entry_permission"] is False


def test_latest_extreme_range_is_classified_high_volatility():
    frame = _history("up")
    frame.iloc[-1, frame.columns.get_loc("High")] = frame["Close"].iloc[-1] * 1.15
    frame.iloc[-1, frame.columns.get_loc("Low")] = frame["Close"].iloc[-1] * 0.85
    result = classify_market_regime(frame)
    assert result["regime"] == "HIGH_VOLATILITY"
    assert result["entry_permission"] is False


@pytest.mark.parametrize("kwargs", [
    {"volatility_lookback": 10},
    {"volatility_percentile": 0.2},
    {"minimum_history": 20},
])
def test_rejects_invalid_configuration(kwargs):
    with pytest.raises(ValueError):
        classify_market_regime(_history(), **kwargs)


def test_uses_only_data_supplied_and_reports_latest_timestamp():
    frame = _history("up")
    result = classify_market_regime(frame)
    assert result["as_of"] == frame.index[-1]
    assert result["history_bars"] == len(frame)
