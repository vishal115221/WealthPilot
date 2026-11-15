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
    dates = pd.bdate_range("2022-01-03", periods=180)
    return pd.DataFrame({"Close": [100 + i * 0.1 for i in range(len(dates))]}, index=dates)


def test_report_connects_proposal_experiment_and_nifty_benchmark():
    trades = _trades()
    report = run_strategy_proposal_experiment(
        _proposal(), trades, trades, _benchmark(),
        train_end="2022-03-01",
        validation_end="2022-06-01",
        minimum_trades_per_oos_period=5,
    )
    assert report["proposal"]["version_id"]
    assert report["nifty_benchmark"]["validation"]["return_pct"] is not None
    assert report["evidence_comparison"]["test"]["nifty_buy_and_hold_return_pct"] is not None
    assert report["execution_performed"] is False
    assert report["live_trading_approved"] is False


def test_report_does_not_mark_strategy_eligible_when_experiment_fails():
    candidate = _trades()
    candidate["net_return_pct"] = -1.0
    baseline = _trades()
    report = run_strategy_proposal_experiment(
        _proposal(), candidate, baseline, _benchmark(),
        train_end="2022-03-01",
        validation_end="2022-06-01",
        minimum_trades_per_oos_period=5,
    )
    assert report["status"] == "REJECTED_OR_MORE_EVIDENCE_REQUIRED"


def test_report_rejects_invalid_benchmark():
    with pytest.raises(ValueError, match="Close"):
        run_strategy_proposal_experiment(
            _proposal(), _trades(), _trades(), pd.DataFrame({"Open": [1]}),
            train_end="2022-03-01",
            validation_end="2022-06-01",
            minimum_trades_per_oos_period=1,
        )


def test_report_requires_a_validated_proposal():
    with pytest.raises(TypeError, match="StrategyProposal"):
        run_strategy_proposal_experiment(
            {}, _trades(), _trades(), _benchmark(),
            train_end="2022-03-01",
            validation_end="2022-06-01",
            minimum_trades_per_oos_period=1,
        )
