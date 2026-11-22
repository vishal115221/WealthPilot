"""Reproducible evidence adapters for WealthPilot strategy experiments.

This module converts real evaluator output into a standardized research report.
It does not manufacture review attestations or label retrospective data as an
untouched holdout. A walk-forward report remains WALK_FORWARD_OUT_OF_SAMPLE.
"""
from __future__ import annotations

import hashlib
import inspect
import json
from typing import Callable

import pandas as pd


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def fingerprint_price_history(prices: pd.DataFrame) -> str:
    """Fingerprint ordered candle values, index, columns and dtypes."""
    if not isinstance(prices, pd.DataFrame) or prices.empty:
        raise ValueError("prices must be a non-empty DataFrame.")
    if prices.index.has_duplicates:
        raise ValueError("prices must not contain duplicate index values.")
    metadata = {
        "columns": [str(column) for column in prices.columns],
        "dtypes": [str(dtype) for dtype in prices.dtypes],
        "index_name": str(prices.index.name),
        "index_type": type(prices.index).__name__,
    }
    row_hashes = pd.util.hash_pandas_object(prices, index=True).values.tobytes()
    return _sha256(
        json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("utf-8")
        + row_hashes
    )


def fingerprint_strategy_code(strategy_callable: Callable, strategy_version_id: str) -> str:
    """Bind a source-code fingerprint to the immutable proposal version."""
    if not callable(strategy_callable):
        raise TypeError("strategy_callable must be callable.")
    if not isinstance(strategy_version_id, str) or len(strategy_version_id) != 64:
        raise ValueError("strategy_version_id must be a 64-character proposal version.")
    try:
        source = inspect.getsource(strategy_callable)
    except (OSError, TypeError) as exc:
        raise ValueError("Strategy source is unavailable; cannot fingerprint evaluator.") from exc
    payload = {
        "strategy_version_id": strategy_version_id,
        "module": getattr(strategy_callable, "__module__", ""),
        "qualified_name": getattr(strategy_callable, "__qualname__", ""),
        "source": source,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return _sha256(canonical.encode("utf-8"))


def build_walk_forward_evidence(
    *,
    prices: pd.DataFrame,
    walk_forward_result: dict,
    strategy_version_id: str,
    strategy_callable: Callable,
    review_attestations: dict | None = None,
    holdout_frozen_before_evaluation: bool = False,
) -> dict:
    """Build evidence from an actual rolling walk-forward result.

    Review attestations default to false and are never inferred from returns.
    The output is explicitly not an untouched holdout and therefore cannot
    independently qualify for PAPER_REVIEW_REQUIRED.
    """
    if not isinstance(walk_forward_result, dict):
        raise TypeError("walk_forward_result must be a dictionary.")
    folds = walk_forward_result.get("folds")
    if not isinstance(folds, pd.DataFrame) or folds.empty:
        raise ValueError("walk_forward_result must contain non-empty fold records.")
    summary = walk_forward_result.get("out_of_sample_summary")
    if not isinstance(summary, dict):
        raise ValueError("walk_forward_result is missing out_of_sample_summary.")
    required_summary = ("trades", "expectancy_per_trade_pct", "profit_factor", "trade_sequence_drawdown_pct")
    missing = [key for key in required_summary if key not in summary]
    if missing:
        raise ValueError(f"walk-forward summary is missing metrics: {missing}")
    if not isinstance(strategy_version_id, str) or len(strategy_version_id) != 64:
        raise ValueError("strategy_version_id must be a 64-character proposal version.")

    attestations = review_attestations or {}
    if not isinstance(attestations, dict):
        raise TypeError("review_attestations must be a dictionary.")
    flag_names = (
        "data_quality_passed",
        "no_lookahead_review_passed",
        "net_of_costs",
        "benchmark_comparison_passed",
        "deterministic_risk_review_passed",
        "paper_simulation_compatibility_passed",
    )
    flags = {name: attestations.get(name) is True for name in flag_names}
    test_starts = [str(value) for value in folds["test_start"].dropna().tolist()]
    test_ends = [str(value) for value in folds["test_end"].dropna().tolist()]
    if not test_starts or not test_ends:
        raise ValueError("walk-forward folds must contain test_start and test_end dates.")

    return {
        "holdout_type": "WALK_FORWARD_OUT_OF_SAMPLE",
        "dataset_fingerprint": fingerprint_price_history(prices),
        "strategy_code_fingerprint": fingerprint_strategy_code(strategy_callable, strategy_version_id),
        "strategy_version_id": strategy_version_id,
        "holdout_start": min(test_starts),
        "holdout_end": max(test_ends),
        "holdout_frozen_before_evaluation": holdout_frozen_before_evaluation is True,
        "data_quality_passed": flags["data_quality_passed"],
        "no_lookahead_review_passed": flags["no_lookahead_review_passed"],
        "net_of_costs": flags["net_of_costs"],
        "benchmark_comparison_passed": flags["benchmark_comparison_passed"],
        "deterministic_risk_review_passed": flags["deterministic_risk_review_passed"],
        "paper_simulation_compatibility_passed": flags["paper_simulation_compatibility_passed"],
        "trade_count": int(summary["trades"]),
        "expectancy_pct": summary["expectancy_per_trade_pct"],
        "profit_factor": summary["profit_factor"],
        "max_drawdown_pct": summary["trade_sequence_drawdown_pct"],
        "fold_count": int(walk_forward_result.get("fold_count", len(folds))),
        "tested_fold_count": int(walk_forward_result.get("tested_fold_count", 0)),
        "methodology": walk_forward_result.get("methodology", ""),
        "interpretation": (
            "Rolling walk-forward evidence only. This is not an untouched prospective holdout "
            "and cannot independently qualify for paper-review eligibility."
        ),
    }


def build_research_report(
    *,
    proposal_version_id: str,
    promotion_evidence: dict,
    experiment: dict | None = None,
) -> dict:
    """Wrap standardized evidence in the strict registry report contract."""
    if not isinstance(proposal_version_id, str) or len(proposal_version_id) != 64:
        raise ValueError("proposal_version_id must be a 64-character proposal version.")
    if not isinstance(promotion_evidence, dict):
        raise TypeError("promotion_evidence must be a dictionary.")
    if promotion_evidence.get("strategy_version_id") != proposal_version_id:
        raise ValueError("Evidence strategy version does not match the proposal version.")
    return {
        "proposal": {"version_id": proposal_version_id},
        "status": "EVIDENCE_RECORDED_NOT_PROMOTED",
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
        "promotion_evidence": promotion_evidence,
        "experiment": experiment or {},
        "portfolio_level_comparison": None,
        "nifty_benchmark": {},
        "comparison_contract": {
            "evidence_source": "REPRODUCIBLE_WALK_FORWARD_ADAPTER",
            "promotion_is_automatic": False,
        },
    }
