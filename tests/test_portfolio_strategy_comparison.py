import pandas as pd
import pytest

from scanner.portfolio_strategy_comparison import evaluate_portfolio_strategy_comparison


def _result(values, dates):
    return {"equity_curve": pd.DataFrame({"date": dates, "equity": values})}


def _config():
    return {
        "universe": "NSE_EQUITY",
        "symbols": ["AAA", "BBB"],
        "timeframe": "daily",
        "start_date": "2025-01-01",
        "end_date": "2025-01-03",
        "initial_capital": 60000,
        "execution_model": "next_session_open",
        "round_trip_cost_bps": 20,
        "holding_sessions": 20,
        "risk_per_trade_pct": 0.5,
        "max_positions": 3,
    }


def test_comparison_uses_daily_portfolio_equity_and_aligned_benchmark():
    dates = pd.bdate_range("2025-01-01", periods=3)
    benchmark = pd.DataFrame({"Close": [100, 105, 110]}, index=dates)
    result = evaluate_portfolio_strategy_comparison(
        _result([60000, 61000, 60600], dates),
        _result([60000, 60500, 60300], dates),
        candidate_config=_config(),
        baseline_config=_config(),
        benchmark=benchmark,
    )
    assert result["candidate"]["final_equity"] == 60600
    assert result["candidate"]["total_return_pct"] == pytest.approx(1.0)
    assert result["candidate"]["max_drawdown_pct"] == pytest.approx(-0.656, abs=0.001)
    assert result["benchmark"]["total_return_pct"] == pytest.approx(10.0)
    assert result["candidate_vs_baseline_return_pct_points"] == pytest.approx(0.5)
    assert result["research_only"] is True
    assert result["live_trading_approved"] is False
    assert result["execution_performed"] is False


def test_comparison_rejects_mismatched_assumptions():
    dates = pd.bdate_range("2025-01-01", periods=3)
    baseline = _config()
    candidate = _config()
    candidate["round_trip_cost_bps"] = 30
    with pytest.raises(ValueError, match="assumptions must match"):
        evaluate_portfolio_strategy_comparison(
            _result([60000, 61000, 60600], dates),
            _result([60000, 60500, 60300], dates),
            candidate_config=candidate,
            baseline_config=baseline,
            benchmark=pd.DataFrame({"Close": [100, 105, 110]}, index=dates),
        )


def test_comparison_rejects_different_valuation_dates():
    dates = pd.bdate_range("2025-01-01", periods=3)
    shifted = dates + pd.Timedelta(days=1)
    with pytest.raises(ValueError, match="identical valuation dates"):
        evaluate_portfolio_strategy_comparison(
            _result([60000, 61000, 60600], dates),
            _result([60000, 60500, 60300], shifted),
            candidate_config=_config(),
            baseline_config=_config(),
            benchmark=pd.DataFrame({"Close": [100, 105, 110]}, index=dates),
        )


def test_comparison_requires_full_benchmark_coverage():
    dates = pd.bdate_range("2025-01-01", periods=3)
    benchmark = pd.DataFrame({"Close": [100, 105]}, index=dates[:2])
    with pytest.raises(ValueError, match="cover the full"):
        evaluate_portfolio_strategy_comparison(
            _result([60000, 61000, 60600], dates),
            _result([60000, 60500, 60300], dates),
            candidate_config=_config(),
            baseline_config=_config(),
            benchmark=benchmark,
        )
