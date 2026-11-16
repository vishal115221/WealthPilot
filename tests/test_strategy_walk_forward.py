import pandas as pd

import scripts.run_strategy_walk_forward as walk_forward


def _history():
    dates = pd.bdate_range("2025-01-01", periods=5)
    return pd.DataFrame({
        "Open": [100.0] * 5,
        "High": [101.0] * 5,
        "Low": [99.0] * 5,
        "Close": [100.0] * 5,
        "Volume": [1000] * 5,
    }, index=dates)


def _trade(symbol, entry_date, exit_date, net_return=10.0):
    return {
        "symbol": symbol,
        "signal_date": entry_date - pd.offsets.BDay(1),
        "entry_date": entry_date,
        "exit_date": exit_date,
        "entry_price": 100.0,
        "stop_loss": 90.0,
        "exit_price": 110.0,
        "exit_reason": "TARGET_2",
        "net_return_pct": net_return,
        "gross_return_pct": net_return + 0.2,
        "holding_sessions": 1,
    }


def test_make_windows_are_ordered_and_cover_all_dates():
    dates = list(pd.bdate_range("2020-01-01", periods=100))
    windows = walk_forward._make_windows(dates)

    assert [item[0] for item in windows] == ["TRAIN", "VALIDATION", "TEST"]
    assert windows[0][1] == dates[0]
    assert windows[-1][2] == dates[-1]
    assert windows[0][2] < windows[1][1] < windows[1][2] < windows[2][1]


def test_evaluation_window_resets_portfolio_and_excludes_boundary_trades(monkeypatch):
    history = _history()
    dates = history.index
    start, end = dates[2], dates[4]
    candidates = pd.DataFrame([
        _trade("AAA", dates[1], dates[2], 50.0),  # entry before window
        _trade("AAA", dates[2], dates[3], 10.0),  # valid in-window trade
        _trade("AAA", dates[4], dates[5] if len(dates) > 5 else dates[4] + pd.offsets.BDay(1), 80.0),
    ])

    def fake_evaluator(prices, *, symbol, **kwargs):
        return {"trades": candidates.copy(), "rejection_counts": pd.DataFrame()}

    monkeypatch.setattr(walk_forward, "evaluate_swing_strategy_history", fake_evaluator)
    monkeypatch.setattr(walk_forward, "evaluate_pullback_swing_history", fake_evaluator)

    result = walk_forward._evaluate_window(
        {"AAA": history},
        pd.DataFrame({"Close": [100.0] * 5}, index=dates),
        start,
        end,
        2,
        {
            "initial_capital": 60000.0,
            "round_trip_cost_bps": 20.0,
            "holding_sessions": 20,
            "risk_per_trade_pct": 0.5,
            "max_positions": 3,
        },
    )

    for strategy in ("current_baseline", "pullback_challenger"):
        window_result = result[strategy]
        assert window_result["eligible_trades"] == 1
        assert window_result["summary"]["trades"] == 1
        assert window_result["summary"]["initial_capital"] == 60000.0
        assert window_result["summary"]["final_equity"] == 60300.0
        assert window_result["summary"]["total_return_pct"] == 0.5
        assert window_result["date_start"] == str(start.date())
        assert window_result["portfolio_engine_valuation_start"] == str(start.date())
        assert window_result["portfolio_engine_valuation_end"] == str(end.date())
        assert window_result["regime_performance"]
        assert window_result["regime_performance"][0]["market_regime"] == "NO_TRADE"
        assert window_result["regime_analysis_warning"]
