import pandas as pd
import pytest

import scanner.pullback_swing_backtest as module


def _prices(rows=60):
    index = pd.bdate_range("2025-01-01", periods=rows)
    close = [100.0 + i * 0.2 for i in range(rows)]
    return pd.DataFrame({
        "Open": [value - 0.1 for value in close],
        "High": [value + 0.5 for value in close],
        "Low": [value - 0.5 for value in close],
        "Close": close,
        "Volume": [100_000] * rows,
    }, index=index)


def test_pullback_strategy_enters_after_completed_ema_reclaim(monkeypatch):
    prices = _prices()

    def indicators(frame):
        result = frame.copy()
        result["EMA_20"] = result["Close"] - 0.5
        result["SMA_20"] = result["Close"] - 1.0
        result["SMA_50"] = result["Close"] - 2.0
        result["ATR_14"] = 2.0
        result["RSI_14"] = 55.0
        result["MACD_HIST"] = 0.5
        # Only the first eligible signal candle touches the EMA20.
        result["Low"] = result["EMA_20"] + 0.1
        result.iloc[50, result.columns.get_loc("Low")] = result.iloc[50]["EMA_20"] - 0.1
        return result

    monkeypatch.setattr(module, "add_indicators", indicators)
    result = module.evaluate_pullback_swing_history(prices, holding_sessions=5)
    assert len(result["trades"]) == 1
    trade = result["trades"].iloc[0]
    assert trade["signal_date"] == prices.index[50]
    assert trade["entry_date"] == prices.index[51]
    assert trade["stop_loss"] == pytest.approx(trade["entry_price"] - 3.0)
    assert trade["target_2"] == pytest.approx(trade["entry_price"] + 6.0)
    assert result["summary"]["trades"] == 1


@pytest.mark.parametrize("kwargs, message", [
    ({"holding_sessions": 0}, "positive integer"),
    ({"round_trip_cost_bps": -1}, "between 0 and 500"),
])
def test_pullback_strategy_validates_parameters(kwargs, message):
    with pytest.raises(ValueError, match=message):
        module.evaluate_pullback_swing_history(_prices(), **kwargs)


def test_pullback_strategy_requires_volume():
    with pytest.raises(ValueError, match="missing"):
        module.evaluate_pullback_swing_history(_prices().drop(columns=["Volume"]))
