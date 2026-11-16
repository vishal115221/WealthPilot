import numpy as np
import pandas as pd
import pytest

from scanner.regime_strategy_analysis import analyse_strategy_performance_by_regime


def _history(periods=150):
    dates = pd.bdate_range("2024-01-01", periods=periods, tz="UTC")
    close = np.linspace(100.0, 180.0, periods)
    series = pd.Series(close, index=dates)
    return pd.DataFrame({
        "Open": series * 0.999,
        "High": series * 1.01,
        "Low": series * 0.99,
        "Close": series,
        "Volume": 100000,
    }, index=dates)


def _trades(dates):
    return pd.DataFrame([
        {"signal_date": dates[-3], "net_return_pct": 2.0, "exit_reason": "TARGET_2", "holding_sessions": 5},
        {"signal_date": dates[-2], "net_return_pct": -1.0, "exit_reason": "STOP_LOSS", "holding_sessions": 2},
        {"signal_date": dates[-1], "net_return_pct": 0.5, "exit_reason": "TIME_EXIT", "holding_sessions": 10},
    ])


def test_regime_analysis_classifies_as_of_signal_date_and_summarises():
    history = _history()
    trades = _trades(history.index)
    result = analyse_strategy_performance_by_regime(
        market_history=history,
        strategy_trades={"baseline": trades},
        minimum_trades_for_interpretation=2,
    )

    details = result["trade_details"]
    assert len(details) == 3
    assert set(details["market_regime"]) == {"BULL_TREND"}
    assert set(details["strategy"]) == {"baseline"}
    summary = result["summary"].iloc[0]
    assert summary["trades"] == 3
    assert summary["win_rate_pct"] == pytest.approx(66.67)
    assert summary["expectancy_per_trade_pct"] == pytest.approx(0.5)
    assert summary["sample_status"] == "MINIMUM_SAMPLE_MET"
    assert result["strategy_switching_approved"] is False


def test_future_candles_do_not_change_past_signal_regime():
    history = _history()
    signal_date = history.index[-5]
    trades = pd.DataFrame([{
        "signal_date": signal_date, "net_return_pct": 1.0,
        "exit_reason": "TARGET_2", "holding_sessions": 3,
    }])
    baseline = analyse_strategy_performance_by_regime(
        market_history=history, strategy_trades={"baseline": trades}
    )
    altered = history.copy()
    altered.loc[altered.index > signal_date, ["Open", "High", "Low", "Close"]] *= 0.5
    after = analyse_strategy_performance_by_regime(
        market_history=altered, strategy_trades={"baseline": trades}
    )
    assert baseline["trade_details"].iloc[0]["market_regime"] == after["trade_details"].iloc[0]["market_regime"]


def test_rejects_missing_trade_columns():
    with pytest.raises(ValueError):
        analyse_strategy_performance_by_regime(
            market_history=_history(),
            strategy_trades={"bad": pd.DataFrame([{"signal_date": "2024-01-01"}])},
        )
