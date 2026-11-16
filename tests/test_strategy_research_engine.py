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


def _report(version_id, status="REJECTED_OR_MORE_EVIDENCE_REQUIRED"):
    return {
        "proposal": {"version_id": version_id},
        "status": status,
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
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


def test_failed_evidence_marks_proposal_rejected(tmp_path):
    path = tmp_path / "research.jsonl"
    entry = register_proposal(_proposal(), path)
    updated = record_experiment_evidence(entry["version_id"], _report(entry["version_id"]), path)
    assert updated["state"] == "REJECTED"
    assert len(updated["evidence"]) == 1
    with pytest.raises(ValueError, match="terminal state"):
        record_experiment_evidence(entry["version_id"], _report(entry["version_id"]), path)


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
    with pytest.raises(ValueError, match="Invalid lifecycle transition"):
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
