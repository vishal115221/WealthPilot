"""Governed Strategy Research Engine for WealthPilot.

This module manages immutable proposal versions and their evidence lifecycle.
It does not execute proposal code, select live strategies, or place orders.
Only explicitly registered deterministic evaluators may produce backtests.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
from typing import Iterable

from scanner.strategy_proposals import StrategyProposal


LIFECYCLE_STATES = {
    "PROPOSED",
    "BACKTESTED",
    "REJECTED",
    "PAPER_REVIEW_REQUIRED",
    "SHADOW_PAPER",
    "ARCHIVED",
}
TERMINAL_STATES = {"REJECTED", "ARCHIVED"}


# Conservative default gates for requesting a human paper-trading review.
# These thresholds are policy defaults, not a guarantee of future profitability.
PROMOTION_MIN_TRADES = 30
PROMOTION_MIN_PROFIT_FACTOR = 1.2
PROMOTION_MAX_DRAWDOWN_PCT = 10.0
REQUIRED_PROMOTION_FLAGS = (
    "holdout_frozen_before_evaluation",
    "data_quality_passed",
    "no_lookahead_review_passed",
    "net_of_costs",
    "benchmark_comparison_passed",
    "deterministic_risk_review_passed",
    "paper_simulation_compatibility_passed",
)


def assess_promotion_evidence(evidence: dict) -> dict:
    """Assess a standardized, untouched-holdout report; never trust its status label."""
    if not isinstance(evidence, dict):
        raise TypeError("promotion_evidence must be a dictionary.")
    failures = []
    if evidence.get("holdout_type") != "UNTOUCHED_OUT_OF_SAMPLE":
        failures.append("An untouched out-of-sample holdout is required.")
    for fingerprint in ("dataset_fingerprint", "strategy_code_fingerprint"):
        value = evidence.get(fingerprint)
        if not isinstance(value, str) or len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value.lower()):
            failures.append(f"{fingerprint} must be a 64-character hexadecimal SHA-256 fingerprint.")
    try:
        holdout_start = date.fromisoformat(str(evidence.get("holdout_start", "")))
        holdout_end = date.fromisoformat(str(evidence.get("holdout_end", "")))
        if holdout_start >= holdout_end:
            failures.append("holdout_start must be earlier than holdout_end.")
    except (TypeError, ValueError):
        failures.append("Valid ISO holdout_start and holdout_end dates are required.")
    for flag in REQUIRED_PROMOTION_FLAGS:
        if evidence.get(flag) is not True:
            failures.append(f"{flag} must be explicitly true.")

    trade_count = evidence.get("trade_count")
    if isinstance(trade_count, bool) or not isinstance(trade_count, int):
        failures.append("trade_count must be an integer.")
    elif trade_count < PROMOTION_MIN_TRADES:
        failures.append(f"At least {PROMOTION_MIN_TRADES} completed out-of-sample trades are required.")

    def finite_number(key):
        value = evidence.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            failures.append(f"{key} must be a finite number.")
            return None
        number = float(value)
        if not math.isfinite(number):
            failures.append(f"{key} must be a finite number.")
            return None
        return number

    expectancy = finite_number("expectancy_pct")
    if expectancy is not None and expectancy <= 0:
        failures.append("Out-of-sample expectancy must be positive.")
    profit_factor = finite_number("profit_factor")
    if profit_factor is not None and profit_factor < PROMOTION_MIN_PROFIT_FACTOR:
        failures.append(f"Profit factor must be at least {PROMOTION_MIN_PROFIT_FACTOR}.")
    drawdown = finite_number("max_drawdown_pct")
    if drawdown is not None and (drawdown > 0 or abs(drawdown) > PROMOTION_MAX_DRAWDOWN_PCT):
        failures.append(f"Maximum drawdown must be between -{PROMOTION_MAX_DRAWDOWN_PCT}% and 0%.")

    return {
        "eligible_for_paper_review": not failures,
        "failures": failures,
        "policy": {
            "minimum_completed_trades": PROMOTION_MIN_TRADES,
            "minimum_profit_factor": PROMOTION_MIN_PROFIT_FACTOR,
            "maximum_drawdown_pct": -PROMOTION_MAX_DRAWDOWN_PCT,
            "holdout_type": "UNTOUCHED_OUT_OF_SAMPLE",
            "required_flags": list(REQUIRED_PROMOTION_FLAGS),
        },
    }

# Fixed, reviewable seed hypotheses. Parameters are metadata, never executable code.
SEED_PROPOSALS = (
    StrategyProposal(
        name="Bull 20 Session Volume Breakout",
        hypothesis=(
            "A completed daily close above the prior 20-session high, with "
            "benchmark BULL_TREND and relative volume confirmation, may capture "
            "persistent upside momentum."
        ),
        family="breakout",
        timeframe="daily",
        universe="NSE_EQUITY",
        parameters={
            "breakout_lookback": 20,
            "relative_volume_min": 1.5,
            "stop_atr_multiple": 2.0,
            "target_r_multiple": 2.0,
            "holding_sessions": 20,
            "required_market_regime": "BULL_TREND",
        },
        rationale="Predeclared baseline hypothesis; not a recommendation.",
    ),
    StrategyProposal(
        name="Sideways Lower Band Reversion",
        hypothesis=(
            "In a benchmark SIDEWAYS regime, a close below the lower 20-session "
            "Bollinger band with RSI14 below 35 may revert toward SMA20."
        ),
        family="mean_reversion",
        timeframe="daily",
        universe="NSE_EQUITY",
        parameters={
            "band_lookback": 20,
            "band_standard_deviations": 2.0,
            "rsi_max": 35,
            "stop_atr_multiple": 1.5,
            "exit_reference": "SMA20",
            "holding_sessions": 10,
            "required_market_regime": "SIDEWAYS",
        },
        rationale="Predeclared baseline hypothesis; not a recommendation.",
    ),
)


def seed_proposals() -> list[dict]:
    """Return canonical versioned seed proposals without writing to disk."""
    return [proposal.to_record() for proposal in SEED_PROPOSALS]


def load_registry(path: str | Path) -> list[dict]:
    """Load a JSONL research ledger; reject malformed or duplicate versions."""
    ledger = Path(path)
    if not ledger.exists():
        return []
    records = []
    seen = set()
    with ledger.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid registry JSON on line {line_number}.") from exc
            version = record.get("version_id")
            if not isinstance(version, str) or not version:
                raise ValueError(f"Missing version_id on registry line {line_number}.")
            if version in seen:
                raise ValueError(f"Duplicate strategy version on registry line {line_number}.")
            if record.get("state") not in LIFECYCLE_STATES:
                raise ValueError(f"Invalid lifecycle state on registry line {line_number}.")
            seen.add(version)
            records.append(record)
    return records


def register_proposal(proposal: StrategyProposal, path: str | Path) -> dict:
    """Append a new proposal version once; repeated registration is idempotent."""
    record = proposal.to_record()
    ledger = Path(path)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    records = load_registry(ledger)
    existing = next((item for item in records if item["version_id"] == record["version_id"]), None)
    if existing is not None:
        return existing
    entry = {
        **record,
        "state": "PROPOSED",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "evidence": [],
        "human_approval_required": True,
    }
    with ledger.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
    return entry


def record_experiment_evidence(
    version_id: str,
    report: dict,
    path: str | Path,
) -> dict:
    """Append standardized evidence and derive review eligibility from its contents.

    A report's free-form status label is never trusted. Historical evidence that
    lacks a frozen untouched holdout or any required metric remains BACKTESTED.
    Passing evidence only requests human paper review; it never activates paper
    execution or live trading.
    """
    if not isinstance(report, dict):
        raise TypeError("report must be a dictionary.")
    if report.get("live_trading_approved") is not False:
        raise ValueError("Research evidence must explicitly keep live trading disabled.")
    if report.get("execution_performed") is not False:
        raise ValueError("Research evidence must explicitly confirm no execution.")
    if report.get("research_only") is not True:
        raise ValueError("Only research-only reports can enter the registry.")
    records = load_registry(path)
    index = next((i for i, item in enumerate(records) if item["version_id"] == version_id), None)
    if index is None:
        raise KeyError(f"Unknown strategy version: {version_id}")
    current = records[index]
    if current["state"] in TERMINAL_STATES:
        raise ValueError(f"Cannot add evidence to terminal state {current['state']}.")
    proposal_version = report.get("proposal", {}).get("version_id")
    if proposal_version != version_id:
        raise ValueError("Evidence proposal version does not match the registry version.")

    promotion_assessment = assess_promotion_evidence(report.get("promotion_evidence", {}))
    evidence = {
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "reported_status_untrusted": report.get("status", "UNKNOWN"),
        "promotion_assessment": promotion_assessment,
        "promotion_evidence": report.get("promotion_evidence", {}),
        "experiment": report.get("experiment"),
        "portfolio_level_comparison": report.get("portfolio_level_comparison"),
        "nifty_benchmark": report.get("nifty_benchmark"),
        "assumptions": report.get("comparison_contract"),
    }
    current.setdefault("evidence", []).append(evidence)
    current["state"] = (
        "PAPER_REVIEW_REQUIRED"
        if promotion_assessment["eligible_for_paper_review"]
        else "BACKTESTED"
    )
    current["human_approval_required"] = True
    current["live_trading_approved"] = False
    _rewrite_registry(path, records)
    return current


def set_human_review_state(
    version_id: str,
    new_state: str,
    path: str | Path,
    *,
    approved_by: str,
    reason: str,
) -> dict:
    """Record an explicit human lifecycle decision; no live state exists here."""
    allowed = {
        "PAPER_REVIEW_REQUIRED": {"SHADOW_PAPER", "ARCHIVED", "REJECTED"},
        "SHADOW_PAPER": {"ARCHIVED", "REJECTED"},
        "PROPOSED": {"ARCHIVED"},
        "BACKTESTED": {"ARCHIVED"},
    }
    if new_state not in LIFECYCLE_STATES or new_state == "PROPOSED":
        raise ValueError("Unsupported target lifecycle state.")
    if not isinstance(approved_by, str) or not approved_by.strip():
        raise ValueError("approved_by is required for a human decision.")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("reason is required for a human decision.")
    records = load_registry(path)
    index = next((i for i, item in enumerate(records) if item["version_id"] == version_id), None)
    if index is None:
        raise KeyError(f"Unknown strategy version: {version_id}")
    current = records[index]
    if new_state not in allowed.get(current["state"], set()):
        raise ValueError(f"Invalid lifecycle transition: {current['state']} -> {new_state}.")
    current["state"] = new_state
    current["human_approval_required"] = True
    current.setdefault("human_decisions", []).append({
        "state": new_state,
        "approved_by": approved_by.strip(),
        "reason": reason.strip(),
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
    })
    _rewrite_registry(path, records)
    return current


def _rewrite_registry(path: str | Path, records: Iterable[dict]) -> None:
    ledger = Path(path)
    temporary = ledger.with_suffix(ledger.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, sort_keys=True, default=str) + "\n")
    temporary.replace(ledger)
