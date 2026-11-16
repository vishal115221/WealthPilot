import pandas as pd
import pytest

import scanner.swing_portfolio_backtest as module


def _history():
    dates = pd.bdate_range("2025-01-01", periods=3)
    return pd.DataFrame({
        "Open": [100.0, 100.0, 110.0],
        "High": [101.0, 112.0, 111.0],
        "Low": [99.0, 99.0, 109.0],
        "Close": [100.0, 110.0, 110.0],
        "Volume": [1000, 1100, 1200],
    }, index=dates)


def _trade(symbol, dates, net_return=10.0):
    return {
        "symbol": symbol,
        "signal_date": dates[0],
        "entry_date": dates[1],
        "exit_date": dates[2],
        "entry_price": 100.0,
        "stop_loss": 90.0,
        "target_1": 115.0,
        "target_2": 125.0,
        "exit_price": 110.0,
        "exit_reason": "TARGET_2",
        "net_return_pct": net_return,
        "gross_return_pct": net_return + 0.2,
        "holding_sessions": 1,
        "score": 80,
        "score_coverage": "100%",
        "target_1_hit": False,
        "target_2_hit": True,
    }


def test_shared_capital_portfolio_sizes_and_tracks_equity(monkeypatch):
    dates = _history().index
    def fake_evaluate(prices, *, symbol, **kwargs):
        return {
            "trades": pd.DataFrame([_trade(symbol, dates)]),
            "rejection_counts": pd.DataFrame(),
        }

    monkeypatch.setattr(module, "evaluate_swing_strategy_history", fake_evaluate)
    result = module.evaluate_swing_portfolio(
        {"AAA": _history()}, initial_capital=60_000,
        risk_per_trade_pct=0.5, max_positions=3,
    )

    trade = result["trades"].iloc[0]
    assert trade["quantity"] == 30
    assert trade["allocated_capital"] == 3000
    assert trade["risk_budget"] == 300
    assert result["summary"]["final_equity"] == pytest.approx(60_300)
    assert result["summary"]["total_return_pct"] == pytest.approx(0.5)
    assert result["summary"]["trades"] == 1
    assert result["equity_curve"].iloc[-1]["open_positions"] == 0
    assert result["summary"]["days_with_positions"] == 1
    assert result["summary"]["days_with_positions_pct"] == pytest.approx(33.33)
    assert result["summary"]["average_invested_market_value"] == pytest.approx(1100)
    assert result["summary"]["average_cash_balance"] == pytest.approx(59100)
    assert result["summary"]["average_capital_utilisation_pct"] == pytest.approx(1.82)
    assert result["summary"]["exit_reason_counts"] == {"TARGET_2": 1}
    assert result["summary"]["exit_reason_net_pnl_inr"] == {"TARGET_2": 300.0}


def test_global_concurrent_position_limit_uses_one_shared_portfolio(monkeypatch):
    dates = _history().index
    def fake_evaluate(prices, *, symbol, **kwargs):
        return {
            "trades": pd.DataFrame([_trade(symbol, dates)]),
            "rejection_counts": pd.DataFrame(),
        }

    monkeypatch.setattr(module, "evaluate_swing_strategy_history", fake_evaluate)
    result = module.evaluate_swing_portfolio(
        {"AAA": _history(), "BBB": _history()},
        initial_capital=60_000, max_positions=1,
    )

    assert len(result["trades"]) == 1
    assert len(result["skipped_entries"]) == 1
    assert result["skipped_entries"].iloc[0]["reason"] == "MAX_CONCURRENT_POSITIONS"


def test_portfolio_backtest_includes_benchmark_return(monkeypatch):
    dates = _history().index
    def fake_evaluate(prices, *, symbol, **kwargs):
        return {
            "trades": pd.DataFrame([_trade(symbol, dates)]),
            "rejection_counts": pd.DataFrame(),
        }

    monkeypatch.setattr(module, "evaluate_swing_strategy_history", fake_evaluate)
    benchmark = pd.DataFrame({"Close": [100.0, 105.0, 110.0]}, index=dates)
    result = module.evaluate_swing_portfolio(
        {"AAA": _history()}, benchmark=benchmark,
    )
    assert result["summary"]["benchmark_return_pct"] == pytest.approx(10.0)
    assert result["summary"]["benchmark_cagr_pct"] > 0


@pytest.mark.parametrize("kwargs, message", [
    ({"initial_capital": 0}, "initial_capital"),
    ({"risk_per_trade_pct": 0}, "risk_per_trade_pct"),
    ({"max_positions": 0}, "max_positions"),
])
def test_portfolio_backtest_validates_risk_and_capital(kwargs, message):
    with pytest.raises(ValueError, match=message):
        module.evaluate_swing_portfolio({"AAA": _history()}, **kwargs)



def test_portfolio_accepts_an_injected_deterministic_strategy(monkeypatch):
    dates = _history().index
    calls = []

    def fake_candidate(prices, *, symbol, **kwargs):
        calls.append((symbol, kwargs["round_trip_cost_bps"], kwargs["holding_sessions"]))
        return {
            "trades": pd.DataFrame([_trade(symbol, dates, net_return=5.0)]),
            "rejection_counts": pd.DataFrame(),
        }

    result = module.evaluate_swing_portfolio(
        {"AAA": _history()},
        strategy_evaluator=fake_candidate,
        round_trip_cost_bps=30,
        holding_sessions=12,
    )
    assert calls == [("AAA", 30, 12)]
    assert result["summary"]["trades"] == 1
    assert result["summary"]["final_equity"] > result["summary"]["initial_capital"]
