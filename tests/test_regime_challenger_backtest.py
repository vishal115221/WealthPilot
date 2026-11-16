import pandas as pd
import pytest

from scanner.regime_challenger_backtest import (
    evaluate_bull_breakout_history,
    evaluate_sideways_mean_reversion_history,
)


def _prices(rows=150):
    index = pd.bdate_range("2025-01-01", periods=rows)
    close = [100.0 + i * 0.1 for i in range(rows)]
    return pd.DataFrame({
        "Open": [value - 0.05 for value in close],
        "High": [value + 0.5 for value in close],
        "Low": [value - 0.5 for value in close],
        "Close": close,
        "Volume": [100_000] * rows,
    }, index=index)


@pytest.mark.parametrize("evaluator", [
    evaluate_bull_breakout_history,
    evaluate_sideways_mean_reversion_history,
])
def test_regime_challengers_require_point_in_time_market_regime(evaluator):
    result = evaluator(_prices())
    assert result["trades"].empty
    assert result["rejection_counts"].set_index("reason").loc[
        "MARKET_REGIME_UNAVAILABLE", "count"
    ] > 0


@pytest.mark.parametrize("kwargs, message", [
    ({"holding_sessions": 0}, "positive integer"),
    ({"round_trip_cost_bps": -1}, "between 0 and 500"),
])
def test_bull_breakout_validates_shared_backtest_parameters(kwargs, message):
    with pytest.raises(ValueError, match=message):
        evaluate_bull_breakout_history(_prices(), **kwargs)


def test_challengers_require_volume_column():
    with pytest.raises(ValueError, match="missing"):
        evaluate_bull_breakout_history(_prices().drop(columns=["Volume"]))
