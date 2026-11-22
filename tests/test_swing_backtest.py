import pandas as pd
import pytest

from config.capabilities import set_capability_enabled, require_capability as real_require_capability, CapabilityDisabledError
import scanner.swing_backtest as swing_module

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


def test_swing_backtest_uses_stop_first_when_same_bar_touches_stop_and_target(monkeypatch):
    import scanner.swing_backtest as module

    prices = _prices(100)
    def eligible_scan(history, symbol):
        return {
            "close": 100.0, "atr14": 2.0, "sma20": 98.0, "sma50": 95.0,
            "rsi14": 60.0, "macd_hist": 1.0, "prior_20_low": 99.0,
            "signal": "BULLISH_SETUP", "score": 80, "score_coverage": "100%",
        }

    monkeypatch.setattr(module, "score_latest_candle", eligible_scan)
    entry_index = 51
    prices.iloc[entry_index, prices.columns.get_loc("Open")] = 100.0
    prices.iloc[entry_index, prices.columns.get_loc("High")] = 110.0
    prices.iloc[entry_index, prices.columns.get_loc("Low")] = 90.0

    result = evaluate_swing_strategy_history(prices, holding_sessions=5)
    assert not result["trades"].empty
    assert result["trades"].iloc[0]["exit_reason"] == "STOP_LOSS"


@pytest.mark.parametrize("kwargs, message", [
    ({"holding_sessions": 0}, "positive integer"),
    ({"round_trip_cost_bps": -1}, "between 0 and 500"),
])
def test_swing_backtest_rejects_invalid_parameters(kwargs, message):
    with pytest.raises(ValueError, match=message):
        evaluate_swing_strategy_history(_prices(), **kwargs)


def test_swing_backtest_rejects_missing_ohlc_columns():
    with pytest.raises(ValueError, match="missing columns"):
        evaluate_swing_strategy_history(_prices().drop(columns=["High"]))



def test_backtesting_toggle_blocks_swing_backtest(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("research.backtesting", False, db_path=capability_db)

    monkeypatch.setattr(
        swing_module, "require_capability",
        lambda capability_id: real_require_capability(capability_id, db_path=capability_db),
    )
    with pytest.raises(CapabilityDisabledError, match="disabled"):
        evaluate_swing_strategy_history(_prices(), holding_sessions=10)
