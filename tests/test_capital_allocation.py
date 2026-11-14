import pytest

from risk_manager.capital_allocation import allocate_strategy_capital


def candidate(strategy, score=80, coverage=100, direction="LONG", research_only=True):
    return {
        "strategy": strategy,
        "score": score,
        "score_coverage": coverage,
        "direction": direction,
        "research_only": research_only,
    }


def test_no_candidates_keeps_all_cash_unallocated():
    result = allocate_strategy_capital(50_000, [])

    assert result["allocations"] == {"INTRADAY": 0.0, "SWING": 0.0}
    assert result["cash_reserve"] == 10_000
    assert result["unallocated_cash"] == 40_000
    assert result["execution_enabled"] is False


def test_equal_quality_splits_deployable_cash_equally():
    result = allocate_strategy_capital(
        50_000,
        [candidate("INTRADAY", 80), candidate("SWING", 80)],
    )

    assert result["allocations"] == {"INTRADAY": 20_000, "SWING": 20_000}
    assert result["cash_reserve"] == 10_000
    assert result["allocated_total"] == 40_000
    assert result["unallocated_cash"] == 0
    assert result["risk_approval_required"] is True


def test_higher_quality_strategy_receives_larger_envelope():
    result = allocate_strategy_capital(
        50_000,
        [candidate("INTRADAY", 90), candidate("SWING", 60)],
    )

    assert result["allocations"]["INTRADAY"] > result["allocations"]["SWING"]
    assert result["allocated_total"] <= 40_000


def test_strategy_share_is_capped_and_remainder_stays_unallocated():
    result = allocate_strategy_capital(
        50_000,
        [candidate("INTRADAY", 100), candidate("SWING", 1)],
    )

    assert result["allocations"]["INTRADAY"] == 28_000
    assert result["allocations"]["SWING"] < 12_000
    assert result["unallocated_cash"] > 0


def test_no_trade_and_non_research_candidates_are_excluded():
    result = allocate_strategy_capital(
        50_000,
        [
            candidate("INTRADAY", direction="NO_TRADE"),
            candidate("SWING", research_only=False),
        ],
    )

    assert result["eligible_candidate_counts"] == {"INTRADAY": 0, "SWING": 0}
    assert result["rejected_candidate_count"] == 2
    assert result["allocated_total"] == 0


@pytest.mark.parametrize("cash", [-1, float("nan"), float("inf"), True, "bad"])
def test_invalid_available_cash_is_rejected(cash):
    with pytest.raises(ValueError, match="available_cash"):
        allocate_strategy_capital(cash, [])


@pytest.mark.parametrize("score", [-1, 101, True, 80.5])
def test_invalid_candidate_score_is_rejected(score):
    with pytest.raises(ValueError, match="score"):
        allocate_strategy_capital(50_000, [candidate("SWING", score=score)])


def test_invalid_coverage_is_rejected():
    with pytest.raises(ValueError, match="score_coverage"):
        allocate_strategy_capital(50_000, [candidate("SWING", coverage=101)])


def test_invalid_policy_parameters_are_rejected():
    with pytest.raises(ValueError, match="cash_reserve_fraction"):
        allocate_strategy_capital(50_000, [], cash_reserve_fraction=1)
    with pytest.raises(ValueError, match="max_strategy_share"):
        allocate_strategy_capital(50_000, [], max_strategy_share=0)
