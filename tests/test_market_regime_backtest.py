import numpy as np
import pandas as pd
import pytest

from scanner.market_regime_backtest import evaluate_market_regime_history


def _history(periods=180):
    index = pd.bdate_range("2023-01-02", periods=periods, tz="UTC")
    close = pd.Series(np.linspace(100, 160, periods), index=index)
    return pd.DataFrame({
        "Open": close * 0.999,
        "High": close * 1.005,
        "Low": close * 0.995,
        "Close": close,
        "Volume": 100000,
    }, index=index)


def test_evaluates_forward_returns_after_historical_regime_labels():
    frame = _history()
    result = evaluate_market_regime_history(frame, forward_horizons=(5, 20))
    detail = result["observations"]
    assert not detail.empty
    assert detail.iloc[0]["date"] == frame.index[59]
    assert detail.iloc[0]["forward_return_5d_pct"] > 0
    assert detail.iloc[0]["forward_return_20d_pct"] > 0
    assert result["research_only"] is True
    assert "not strategy backtest" in result["interpretation"]


def test_latest_rows_without_complete_forward_horizon_are_not_fabricated():
    result = evaluate_market_regime_history(_history(100), forward_horizons=(5, 20))
    detail = result["observations"]
    assert pd.isna(detail.iloc[-1]["forward_return_5d_pct"])
    assert pd.isna(detail.iloc[-1]["forward_return_20d_pct"])


def test_reports_buy_and_hold_benchmark_for_same_supplied_period():
    frame = _history()
    result = evaluate_market_regime_history(frame)
    expected = (frame["Close"].iloc[-1] / frame["Close"].iloc[0] - 1) * 100
    assert result["benchmark_buy_and_hold_return_pct"] == pytest.approx(expected, abs=0.0001)


@pytest.mark.parametrize("horizons", [(), (0,), (5, 5), [5, 20]])
def test_rejects_invalid_forward_horizons(horizons):
    with pytest.raises(ValueError):
        evaluate_market_regime_history(_history(), forward_horizons=horizons)
