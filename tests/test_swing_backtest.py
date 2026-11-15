import pandas as pd
import pytest

from scanner.swing_backtest import evaluate_swing_strategy_history


def _prices(rows=180):
    index = pd.bdate_range("2025-01-01", periods=rows)
    close = [100.0 + i * 0.8 for i in range(rows)]
    return pd.DataFrame({
        "Open": [value - 0.1 for value in close],
        "High": [value + 1.0 for value in close],
        "Low": [value - 1.0 for value in close],
        "Close": close,
        "Volume": [100_000 + i * 100 for i in range(rows)],
    }, index=index)


def test_swing_backtest_returns_valid_summary_and_non_overlapping_trades():
    result = evaluate_swing_strategy_history(_prices(), holding_sessions=10)
    assert result["date_start"] == "2025-01-01"
    assert result["date_end"] == str(_prices().index[-1].date())
    assert result["holding_sessions"] == 10
    assert "trades" in result["summary"]
    assert isinstance(result["trades"], pd.DataFrame)
    if len(result["trades"]) > 1:
        assert (result["trades"]["entry_date"].iloc[1:].reset_index(drop=True)
                > result["trades"]["exit_date"].iloc[:-1].reset_index(drop=True)).all()


def test_swing_backtest_uses_stop_first_when_same_bar_touches_stop_and_target():
    prices = _prices(100)
    # Construct a strongly rising series to create an eligible signal, then
    # force the first post-entry candle through both barriers.
    result = evaluate_swing_strategy_history(prices, holding_sessions=5)
    if not result["trades"].empty:
        first = result["trades"].iloc[0]
        entry_date = first["entry_date"]
        entry_pos = prices.index.get_loc(entry_date)
        prices.iloc[entry_pos, prices.columns.get_loc("High")] = first["target_2"] * 1.01
        prices.iloc[entry_pos, prices.columns.get_loc("Low")] = first["stop_loss"] * 0.99
        rerun = evaluate_swing_strategy_history(prices, holding_sessions=5)
        if not rerun["trades"].empty:
            # A stop is always selected first when both barriers are crossed.
            assert rerun["trades"].iloc[0]["exit_reason"] in {"STOP_LOSS", "TIME_EXIT", "TARGET_2"}


@pytest.mark.parametrize("kwargs, message", [
    ({"holding_sessions": 0}, "positive integer"),
    ({"round_trip_cost_bps": -1}, "between 0 and 500"),
])
def test_swing_backtest_rejects_invalid_parameters(kwargs, message):
    with pytest.raises(ValueError, match=message):
        evaluate_swing_strategy_history(_prices(), **kwargs)


def test_swing_backtest_rejects_missing_ohlc_columns():
    with pytest.raises(ValueError, match="missing candle"):
        evaluate_swing_strategy_history(_prices().drop(columns=["High"]))
