import pandas as pd
import pytest

from scanner.strategy_experiment_report import run_strategy_proposal_experiment
from scanner.strategy_proposals import StrategyProposal


def _proposal():
    return StrategyProposal(
        name="Volume Breakout",
        hypothesis="High relative volume breakout may outperform baseline.",
        family="breakout",
        timeframe="daily",
        universe="NSE_EQUITY",
        parameters={"lookback": 20, "relative_volume_min": 1.5},
    )


def _trades():
    dates = pd.bdate_range("2022-01-03", periods=90, freq="3B")
    return pd.DataFrame([
        {"entry_date": dates[i], "exit_date": dates[i] + pd.Timedelta(days=1), "net_return_pct": 1.0}
        for i in range(len(dates))
    ])


def _benchmark():
    dates = pd.bdate_range("2022-01-03", periods=400)
    return pd.DataFrame({"Close": [100 + i * 0.1 for i in range(len(dates))]}, index=dates)


def _config(trades):
    return {
        "universe": "NSE_EQUITY",
        "symbols": ["RELIANCE", "TCS"],
        "timeframe": "daily",
        "start_date": trades["entry_date"].min(),
        "end_date": trades["exit_date"].max(),
        "execution_model": "next_session_open",
        "round_trip_cost_bps": 20,
        "holding_sessions": 20,
    }


def _run(candidate, baseline, benchmark=None, candidate_config=None, baseline_config=None):
    return run_strategy_proposal_experiment(
        _proposal(), candidate, baseline, benchmark if benchmark is not None else _benchmark(),
        candidate_config=candidate_config if candidate_config is not None else _config(candidate),
        baseline_config=baseline_config if baseline_config is not None else _config(baseline),
        train_end="2022-03-01",
        validation_end="2022-06-01",
        minimum_trades_per_oos_period=5,
    )


def test_report_connects_proposal_experiment_and_nifty_benchmark():
    trades = _trades()
    report = _run(trades, trades)
    assert report["proposal"]["version_id"]
    assert report["comparison_contract"]["universe"] == "NSE_EQUITY"
    assert report["nifty_benchmark"]["validation"]["return_pct"] is not None
    assert report["evidence_comparison"]["test"]["nifty_buy_and_hold_return_pct"] is not None
    assert report["execution_performed"] is False
    assert report["live_trading_approved"] is False


def test_report_does_not_mark_strategy_eligible_when_experiment_fails():
    candidate = _trades()
    candidate["net_return_pct"] = -1.0
    baseline = _trades()
    report = _run(candidate, baseline)
    assert report["status"] == "REJECTED_OR_MORE_EVIDENCE_REQUIRED"


def test_report_rejects_invalid_benchmark():
    trades = _trades()
    with pytest.raises(ValueError, match="Close"):
        run_strategy_proposal_experiment(
            _proposal(), trades, trades, pd.DataFrame({"Open": [1]}),
            candidate_config=_config(trades), baseline_config=_config(trades),
            train_end="2022-03-01", validation_end="2022-06-01",
            minimum_trades_per_oos_period=1,
        )


def test_report_requires_a_validated_proposal():
    trades = _trades()
    with pytest.raises(TypeError, match="StrategyProposal"):
        run_strategy_proposal_experiment(
            {}, trades, trades, _benchmark(),
            candidate_config=_config(trades), baseline_config=_config(trades),
            train_end="2022-03-01", validation_end="2022-06-01",
            minimum_trades_per_oos_period=1,
        )


@pytest.mark.parametrize("field, value", [
    ("symbols", ["INFY"]),
    ("round_trip_cost_bps", 35),
    ("execution_model", "same_close"),
    ("timeframe", "weekly"),
    ("universe", "OTHER"),
])
def test_report_rejects_mismatched_candidate_and_baseline_assumptions(field, value):
    trades = _trades()
    baseline_config = _config(trades)
    candidate_config = _config(trades)
    candidate_config[field] = value
    with pytest.raises(ValueError, match="differ"):
        _run(trades, trades, candidate_config=candidate_config, baseline_config=baseline_config)


def test_report_rejects_config_that_does_not_match_proposal():
    trades = _trades()
    candidate_config = _config(trades)
    baseline_config = _config(trades)
    candidate_config["universe"] = baseline_config["universe"] = "US_EQUITY"
    with pytest.raises(ValueError, match="proposal universe"):
        _run(trades, trades, candidate_config=candidate_config, baseline_config=baseline_config)


def test_report_requires_benchmark_to_cover_experiment_dates():
    trades = _trades()
    short_benchmark = _benchmark().iloc[:10]
    with pytest.raises(ValueError, match="cover the full"):
        _run(trades, trades, benchmark=short_benchmark)



def _portfolio_config():
    return {
        "universe": "NSE_EQUITY",
        "symbols": ["RELIANCE", "TCS"],
        "timeframe": "daily",
        "start_date": "2022-01-03",
        "end_date": "2023-07-14",
        "initial_capital": 60000,
        "execution_model": "next_session_open",
        "round_trip_cost_bps": 20,
        "holding_sessions": 20,
        "risk_per_trade_pct": 0.5,
        "max_positions": 3,
    }


def _portfolio_result(dates, equities):
    return {"equity_curve": pd.DataFrame({"date": dates, "equity": equities})}


def test_report_can_include_matched_portfolio_level_comparison():
    trades = _trades()
    dates = _benchmark().index
    candidate_result = _portfolio_result(
        dates, [60000 + index * 10 for index in range(len(dates))]
    )
    baseline_result = _portfolio_result(
        dates, [60000 + index * 5 for index in range(len(dates))]
    )
    report = run_strategy_proposal_experiment(
        _proposal(), trades, trades, _benchmark(),
        candidate_config=_config(trades), baseline_config=_config(trades),
        train_end="2022-03-01", validation_end="2022-06-01",
        minimum_trades_per_oos_period=5,
        candidate_portfolio_result=candidate_result,
        baseline_portfolio_result=baseline_result,
        candidate_portfolio_config=_portfolio_config(),
        baseline_portfolio_config=_portfolio_config(),
    )
    comparison = report["portfolio_level_comparison"]
    assert comparison["candidate"]["final_equity"] > comparison["baseline"]["final_equity"]
    assert comparison["benchmark"]["total_return_pct"] is not None
    assert comparison["research_only"] is True
    assert report["execution_performed"] is False


def test_report_requires_both_portfolio_results_and_configs_together():
    trades = _trades()
    dates = _benchmark().index
    with pytest.raises(ValueError, match="Provide both portfolio results"):
        run_strategy_proposal_experiment(
            _proposal(), trades, trades, _benchmark(),
            candidate_config=_config(trades), baseline_config=_config(trades),
            train_end="2022-03-01", validation_end="2022-06-01",
            minimum_trades_per_oos_period=5,
            candidate_portfolio_result=_portfolio_result(dates, [60000] * len(dates)),
        )
