import json

import pytest

from scanner.strategy_proposals import StrategyProposal
from scanner.strategy_research_engine import (
    SEED_PROPOSALS,
    load_registry,
    record_experiment_evidence,
    register_proposal,
    seed_proposals,
    set_human_review_state,
)


def _proposal():
    return StrategyProposal(
        name="Test Strategy",
        hypothesis="A simple testable hypothesis.",
        family="breakout",
        timeframe="daily",
        universe="NSE_EQUITY",
        parameters={"lookback": 20},
    )


def _promotion_evidence(**changes):
    evidence = {
        "holdout_type": "UNTOUCHED_OUT_OF_SAMPLE",
        "dataset_fingerprint": "a" * 64,
        "strategy_code_fingerprint": "b" * 64,
        "holdout_start": "2025-01-01",
        "holdout_end": "2025-12-31",
        "holdout_frozen_before_evaluation": True,
        "data_quality_passed": True,
        "no_lookahead_review_passed": True,
        "net_of_costs": True,
        "benchmark_comparison_passed": True,
        "deterministic_risk_review_passed": True,
        "paper_simulation_compatibility_passed": True,
        "trade_count": 40,
        "expectancy_pct": 0.35,
        "profit_factor": 1.35,
        "max_drawdown_pct": -8.0,
    }
    evidence.update(changes)
    return evidence


def _report(version_id, status="REJECTED_OR_MORE_EVIDENCE_REQUIRED", **evidence_changes):
    return {
        "proposal": {"version_id": version_id},
        "status": status,
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
        "promotion_evidence": _promotion_evidence(**evidence_changes),
        "experiment": {"promotion_checks": {"positive_out_of_sample_expectancy": False}},
        "portfolio_level_comparison": None,
        "nifty_benchmark": {},
        "comparison_contract": {},
    }


def test_seed_proposals_are_versioned_non_executable_specs():
    records = seed_proposals()
    assert len(records) == len(SEED_PROPOSALS) == 2
    assert all(item["execution_mode"] == "NON_EXECUTABLE_RESEARCH_SPEC" for item in records)
    assert all(item["live_trading_approved"] is False for item in records)


def test_register_proposal_is_idempotent(tmp_path):
    path = tmp_path / "research.jsonl"
    first = register_proposal(_proposal(), path)
    second = register_proposal(_proposal(), path)
    assert first["version_id"] == second["version_id"]
    assert len(load_registry(path)) == 1
    assert first["state"] == "PROPOSED"


def test_evidence_rejects_wrong_version_and_unsafe_reports(tmp_path):
    path = tmp_path / "research.jsonl"
    entry = register_proposal(_proposal(), path)
    with pytest.raises(ValueError, match="version does not match"):
        record_experiment_evidence(entry["version_id"], _report("wrong"), path)
    unsafe = _report(entry["version_id"])
    unsafe["live_trading_approved"] = True
    with pytest.raises(ValueError, match="live trading disabled"):
        record_experiment_evidence(entry["version_id"], unsafe, path)


def test_valid_structured_evidence_requests_human_paper_review(tmp_path):
    path = tmp_path / "research.jsonl"
    entry = register_proposal(_proposal(), path)
    updated = record_experiment_evidence(entry["version_id"], _report(entry["version_id"]), path)
    assert updated["state"] == "PAPER_REVIEW_REQUIRED"
    assert len(updated["evidence"]) == 1


def test_status_label_cannot_bypass_missing_holdout_evidence(tmp_path):
    path = tmp_path / "research.jsonl"
    entry = register_proposal(_proposal(), path)
    report = _report(
        entry["version_id"],
        "ELIGIBLE_FOR_PAPER_TRADING_REVIEW",
        holdout_type="RETROSPECTIVE",
        trade_count=4,
        expectancy_pct=-0.2,
    )
    updated = record_experiment_evidence(entry["version_id"], report, path)
    assessment = updated["evidence"][-1]["promotion_assessment"]
    assert updated["state"] == "BACKTESTED"
    assert assessment["eligible_for_paper_review"] is False
    assert any("untouched out-of-sample" in item.lower() for item in assessment["failures"])
    assert any("completed out-of-sample trades" in item for item in assessment["failures"])
    assert any("expectancy must be positive" in item for item in assessment["failures"])


def test_promotion_evidence_rejects_missing_flags_and_invalid_metrics(tmp_path):
    path = tmp_path / "research.jsonl"
    entry = register_proposal(_proposal(), path)
    report = _report(
        entry["version_id"],
        "ELIGIBLE_FOR_PAPER_TRADING_REVIEW",
        deterministic_risk_review_passed=False,
        profit_factor=float("nan"),
        max_drawdown_pct=-25.0,
    )
    updated = record_experiment_evidence(entry["version_id"], report, path)
    assessment = updated["evidence"][-1]["promotion_assessment"]
    assert updated["state"] == "BACKTESTED"
    assert not assessment["eligible_for_paper_review"]
    assert any("deterministic_risk_review_passed" in item for item in assessment["failures"])
    assert any("profit_factor must be a finite number" in item for item in assessment["failures"])
    assert any("Maximum drawdown" in item for item in assessment["failures"])


def test_passing_historical_evidence_requires_human_paper_review(tmp_path):
    path = tmp_path / "research.jsonl"
    entry = register_proposal(_proposal(), path)
    updated = record_experiment_evidence(
        entry["version_id"],
        _report(entry["version_id"], "ELIGIBLE_FOR_PAPER_TRADING_REVIEW"),
        path,
    )
    assert updated["state"] == "PAPER_REVIEW_REQUIRED"
    assert updated["human_approval_required"] is True
    assert updated["live_trading_approved"] is False


def test_shadow_paper_requires_explicit_human_decision(tmp_path):
    path = tmp_path / "research.jsonl"
    entry = register_proposal(_proposal(), path)
    record_experiment_evidence(
        entry["version_id"],
        _report(entry["version_id"], "ELIGIBLE_FOR_PAPER_TRADING_REVIEW"),
        path,
    )
    with pytest.raises(ValueError, match="approved_by is required"):
        set_human_review_state(
            entry["version_id"], "SHADOW_PAPER", path,
            approved_by="", reason="Looks good",
        )
    updated = set_human_review_state(
        entry["version_id"], "SHADOW_PAPER", path,
        approved_by="user", reason="Approved for monitored paper-only trial",
    )
    assert updated["state"] == "SHADOW_PAPER"
    assert updated["live_trading_approved"] is False
    assert updated["human_decisions"][-1]["reason"]


def test_registry_rejects_corrupt_and_duplicate_records(tmp_path):
    path = tmp_path / "research.jsonl"
    path.write_text("{bad json}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid registry JSON"):
        load_registry(path)
    record = register_proposal(_proposal(), tmp_path / "valid.jsonl")
    valid = tmp_path / "duplicate.jsonl"
    line = json.dumps(record)
    valid.write_text(line + "\n" + line + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate strategy version"):
        load_registry(valid)
