import pandas as pd
import pytest

from scanner.strategy_lab import evaluate_strategy_experiment


def _trades(returns, start="2022-01-03", spacing=3):
    dates = pd.bdate_range(start, periods=len(returns) * spacing)
    rows = []
    for i, value in enumerate(returns):
        entry = dates[i * spacing]
        exit_date = dates[i * spacing + 1]
        rows.append({
            "entry_date": entry,
            "exit_date": exit_date,
            "net_return_pct": value,
        })
    return pd.DataFrame(rows, columns=["entry_date", "exit_date", "net_return_pct"])


def test_candidate_must_pass_validation_and_unseen_test_gates():
    candidate = _trades([1.0] * 90)
    baseline = _trades([0.2] * 90)
    result = evaluate_strategy_experiment(
        candidate,
        baseline,
        train_end="2022-03-01",
        validation_end="2022-06-01",
        minimum_trades_per_oos_period=5,
    )
    assert result["status"] == "ELIGIBLE_FOR_PAPER_TRADING_REVIEW"
    assert all(result["promotion_checks"].values())
    assert result["live_trading_approved"] is False


def test_candidate_with_negative_test_expectancy_is_rejected():
    candidate = _trades([1.0] * 25 + [-2.0] * 35)
    baseline = _trades([0.1] * 60)
    result = evaluate_strategy_experiment(
        candidate,
        baseline,
        train_end="2022-02-01",
        validation_end="2022-03-15",
        minimum_trades_per_oos_period=2,
    )
    assert result["status"] == "REJECTED_OR_MORE_EVIDENCE_REQUIRED"
    assert result["promotion_checks"]["positive_out_of_sample_expectancy"] is False


def test_period_boundaries_exclude_trades_crossing_boundary():
    candidate = pd.DataFrame([
        {"entry_date": "2022-01-03", "exit_date": "2022-01-04", "net_return_pct": 1},
        {"entry_date": "2022-02-01", "exit_date": "2022-02-03", "net_return_pct": 1},
        {"entry_date": "2022-03-01", "exit_date": "2022-03-03", "net_return_pct": 1},
        {"entry_date": "2022-04-01", "exit_date": "2022-04-05", "net_return_pct": 1},
    ])
    result = evaluate_strategy_experiment(
        candidate, candidate,
        train_end="2022-02-15",
        validation_end="2022-03-15",
        minimum_trades_per_oos_period=1,
    )
    assert result["periods"]["train"]["candidate"]["trades"] == 2
    assert result["periods"]["validation"]["candidate"]["trades"] == 1
    assert result["periods"]["test"]["candidate"]["trades"] == 1


def test_rejects_invalid_trade_data():
    bad = pd.DataFrame([{
        "entry_date": "2022-02-03",
        "exit_date": "2022-02-01",
        "net_return_pct": 1.0,
    }])
    with pytest.raises(ValueError, match="exit before entry"):
        evaluate_strategy_experiment(
            bad, _trades([0.1] * 3),
            train_end="2022-02-10",
            validation_end="2022-02-20",
            minimum_trades_per_oos_period=1,
        )


def test_rejects_invalid_period_boundaries_and_thresholds():
    trades = _trades([0.5] * 10)
    with pytest.raises(ValueError, match="later"):
        evaluate_strategy_experiment(
            trades, trades,
            train_end="2022-03-01",
            validation_end="2022-03-01",
        )
    with pytest.raises(ValueError, match="positive integer"):
        evaluate_strategy_experiment(
            trades, trades,
            train_end="2022-03-01",
            validation_end="2022-04-01",
            minimum_trades_per_oos_period=0,
        )
