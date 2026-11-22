import pandas as pd
import pytest

from scanner.experiment_evidence import (
    build_research_report,
    build_walk_forward_evidence,
    fingerprint_price_history,
    fingerprint_strategy_code,
)
from scanner.strategy_proposals import StrategyProposal
from scanner.walk_forward import walk_forward_validate


def _prices(rows=240):
    close = []
    value = 100.0
    for i in range(rows):
        value *= 1.0015 if (i // 35) % 2 == 0 else 0.9995
        close.append(value)
    return pd.DataFrame(
        {
            "Open": [value * 0.999 for value in close],
            "High": [value * 1.006 for value in close],
            "Low": [value * 0.994 for value in close],
            "Close": close,
            "Volume": [100_000 + (i % 7) * 5_000 for i in range(rows)],
        },
        index=pd.bdate_range("2024-01-01", periods=rows),
    )


def _proposal_version():
    proposal = StrategyProposal(
        name="Evidence Test Strategy",
        hypothesis="Test reproducible walk-forward evidence.",
        family="breakout",
        timeframe="daily",
        universe="NSE_EQUITY",
        parameters={"lookback": 20},
    )
    return proposal.to_record()["version_id"]


def _walk_forward():
    return walk_forward_validate(
        _prices(),
        symbol="TEST.NS",
        horizon=5,
        round_trip_cost_bps=20,
        train_sessions=100,
        test_sessions=30,
        step_sessions=30,
        thresholds=(0,),
        minimum_training_trades=1,
    )


def test_price_fingerprint_is_stable_and_changes_with_data():
    prices = _prices()
    first = fingerprint_price_history(prices)
    assert first == fingerprint_price_history(prices.copy())
    changed = prices.copy()
    changed.iloc[-1, changed.columns.get_loc("Close")] += 0.01
    assert first != fingerprint_price_history(changed)
    assert len(first) == 64


def test_strategy_fingerprint_is_bound_to_version():
    version = _proposal_version()
    first = fingerprint_strategy_code(walk_forward_validate, version)
    assert first == fingerprint_strategy_code(walk_forward_validate, version)
    assert first != fingerprint_strategy_code(walk_forward_validate, "f" * 64)


def test_walk_forward_evidence_is_not_mislabelled_as_untouched_holdout():
    prices = _prices()
    version = _proposal_version()
    walk_forward_result = _walk_forward()
    evidence = build_walk_forward_evidence(
        prices=prices,
        walk_forward_result=walk_forward_result,
        strategy_version_id=version,
        strategy_callable=walk_forward_validate,
        review_attestations={
            "data_quality_passed": True,
            "no_lookahead_review_passed": True,
            "net_of_costs": True,
            "benchmark_comparison_passed": True,
            "deterministic_risk_review_passed": True,
            "paper_simulation_compatibility_passed": True,
        },
        holdout_frozen_before_evaluation=True,
    )
    assert evidence["holdout_type"] == "WALK_FORWARD_OUT_OF_SAMPLE"
    assert evidence["dataset_fingerprint"] == fingerprint_price_history(prices)
    assert evidence["strategy_version_id"] == version
    assert evidence["holdout_frozen_before_evaluation"] is True
    assert evidence["trade_count"] == walk_forward_result["out_of_sample_summary"]["trades"]
    assert "not an untouched prospective holdout" in evidence["interpretation"]


def test_report_requires_matching_proposal_version():
    version = _proposal_version()
    evidence = {
        "strategy_version_id": version,
        "holdout_type": "WALK_FORWARD_OUT_OF_SAMPLE",
    }
    report = build_research_report(
        proposal_version_id=version,
        promotion_evidence=evidence,
    )
    assert report["proposal"]["version_id"] == version
    assert report["research_only"] is True
    assert report["live_trading_approved"] is False
    with pytest.raises(ValueError, match="does not match"):
        build_research_report(
            proposal_version_id="0" * 64,
            promotion_evidence=evidence,
        )


def test_invalid_price_history_fingerprint_is_rejected():
    with pytest.raises(ValueError, match="non-empty"):
        fingerprint_price_history(pd.DataFrame())
