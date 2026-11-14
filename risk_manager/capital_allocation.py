"""Deterministic strategy-level cash envelopes for the shared paper account.

This module allocates a planning budget only. It does not size, approve, or
execute trades and cannot override the central per-trade/daily risk engine.
Historical performance weighting is intentionally omitted until sufficient
out-of-sample evidence exists.
"""

from math import isfinite


SUPPORTED_STRATEGIES = ("INTRADAY", "SWING")
DEFAULT_CASH_RESERVE_FRACTION = 0.20
DEFAULT_MAX_STRATEGY_SHARE = 0.70


def _finite_number(value, field):
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite non-negative number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a finite non-negative number.")
    if not isfinite(number) or number < 0:
        raise ValueError(f"{field} must be a finite non-negative number.")
    return number


def _candidate_value(candidate, field):
    if isinstance(candidate, dict):
        return candidate.get(field)
    return getattr(candidate, field, None)


def allocate_strategy_capital(
    available_cash,
    candidates,
    cash_reserve_fraction=DEFAULT_CASH_RESERVE_FRACTION,
    max_strategy_share=DEFAULT_MAX_STRATEGY_SHARE,
):
    """Return score-weighted strategy cash envelopes from one shared cash pool.

    Only LONG research-only candidates with valid score and coverage count.
    Each strategy's quality weight is the mean of score * coverage / 100.
    Strategy envelopes share at most (1 - reserve) of available cash and no
    strategy may receive more than max_strategy_share of that deployable pool.
    Any unused amount remains unallocated cash.

    These envelopes are not position sizes or risk budgets. The central risk
    engine must still approve every proposed trade independently.
    """
    cash = _finite_number(available_cash, "available_cash")
    reserve_fraction = _finite_number(
        cash_reserve_fraction, "cash_reserve_fraction"
    )
    max_share = _finite_number(max_strategy_share, "max_strategy_share")
    if reserve_fraction >= 1:
        raise ValueError("cash_reserve_fraction must be less than 1.")
    if not 0 < max_share <= 1:
        raise ValueError("max_strategy_share must be greater than 0 and at most 1.")

    if not isinstance(candidates, (list, tuple)):
        raise TypeError("candidates must be a list or tuple.")

    quality_by_strategy = {name: [] for name in SUPPORTED_STRATEGIES}
    rejected_count = 0
    for candidate in candidates:
        strategy = _candidate_value(candidate, "strategy")
        direction = _candidate_value(candidate, "direction")
        research_only = _candidate_value(candidate, "research_only")
        if strategy not in SUPPORTED_STRATEGIES or direction != "LONG" or research_only is not True:
            rejected_count += 1
            continue

        score = _candidate_value(candidate, "score")
        coverage = _candidate_value(candidate, "score_coverage")
        if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100:
            raise ValueError("Candidate score must be an integer from 0 to 100.")
        if isinstance(coverage, bool) or not isinstance(coverage, int) or not 0 <= coverage <= 100:
            raise ValueError("Candidate score_coverage must be an integer from 0 to 100.")
        quality_by_strategy[strategy].append(score * coverage / 100.0)

    strategy_quality = {
        name: sum(values) / len(values)
        for name, values in quality_by_strategy.items()
        if values
    }
    deployable = cash * (1.0 - reserve_fraction)
    allocations = {name: 0.0 for name in SUPPORTED_STRATEGIES}

    if strategy_quality and deployable > 0:
        total_quality = sum(strategy_quality.values())
        if total_quality > 0:
            raw_shares = {
                name: quality / total_quality
                for name, quality in strategy_quality.items()
            }
            # Cap any overweight strategy. The capped remainder is deliberately
            # left unallocated rather than silently exceeding another strategy's
            # limit or consuming the cash reserve.
            for name, share in raw_shares.items():
                allocations[name] = deployable * min(share, max_share)

    allocated = sum(allocations.values())
    reserve_cash = cash * reserve_fraction
    unallocated = max(0.0, cash - allocated - reserve_cash)

    return {
        "available_cash": round(cash, 2),
        "deployable_budget": round(deployable, 2),
        "cash_reserve": round(reserve_cash, 2),
        "allocations": {
            name: round(value, 2) for name, value in allocations.items()
        },
        "allocated_total": round(allocated, 2),
        "unallocated_cash": round(unallocated, 2),
        "strategy_quality": {
            name: round(value, 2) for name, value in strategy_quality.items()
        },
        "eligible_candidate_counts": {
            name: len(values) for name, values in quality_by_strategy.items()
        },
        "rejected_candidate_count": rejected_count,
        "allocation_policy": "SCORE_WEIGHTED_CAPPED_CASH_ENVELOPE",
        "cash_reserve_fraction": reserve_fraction,
        "max_strategy_share": max_share,
        "execution_enabled": False,
        "risk_approval_required": True,
    }
