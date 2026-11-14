from datetime import date

import pytest

from ai_layer.budget import AIBudget, AIBudgetExceededError
from ai_layer.policy import (
    AIResearchBrief,
    build_research_context,
    validate_ai_task,
    validate_research_response,
)


class FixedDate:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def test_budget_starts_at_configured_monthly_cap(tmp_path):
    budget = AIBudget(3000, tmp_path / "ai.db", FixedDate(date(2026, 11, 14)))
    assert budget.snapshot() == {
        "month": "2026-11",
        "monthly_budget_inr": 3000.0,
        "spent_inr": 0.0,
        "reserved_inr": 0.0,
        "remaining_inr": 3000.0,
        "available": True,
    }


def test_reserve_settle_and_monthly_cap_enforcement(tmp_path):
    budget = AIBudget(3000, tmp_path / "ai.db", FixedDate(date(2026, 11, 14)))
    reservation = budget.reserve(1200)
    assert budget.snapshot()["reserved_inr"] == 1200

    snapshot = budget.settle(reservation, 1100)
    assert snapshot["spent_inr"] == 1100
    assert snapshot["reserved_inr"] == 0
    assert snapshot["remaining_inr"] == 1900

    with pytest.raises(AIBudgetExceededError):
        budget.reserve(1900.01)


def test_release_returns_reserved_budget(tmp_path):
    budget = AIBudget(3000, tmp_path / "ai.db", FixedDate(date(2026, 11, 14)))
    reservation = budget.reserve(2500)
    snapshot = budget.release(reservation)
    assert snapshot["reserved_inr"] == 0
    assert snapshot["remaining_inr"] == 3000


def test_budget_reservations_are_single_use(tmp_path):
    budget = AIBudget(3000, tmp_path / "ai.db", FixedDate(date(2026, 11, 14)))
    reservation = budget.reserve(100)
    budget.settle(reservation, 100)
    with pytest.raises(ValueError, match="inactive"):
        budget.release(reservation)


def test_monthly_budget_resets_by_calendar_month(tmp_path):
    current = FixedDate(date(2026, 11, 30))
    budget = AIBudget(3000, tmp_path / "ai.db", current)
    reservation = budget.reserve(2500)
    budget.settle(reservation, 2500)

    current.value = date(2026, 12, 1)
    snapshot = budget.snapshot()
    assert snapshot["month"] == "2026-12"
    assert snapshot["spent_inr"] == 0
    assert snapshot["remaining_inr"] == 3000


@pytest.mark.parametrize("value", [-1, float("inf"), float("nan"), True, "invalid"])
def test_budget_rejects_invalid_amounts(tmp_path, value):
    with pytest.raises(ValueError):
        AIBudget(value, tmp_path / "ai.db")


def test_budget_blocks_request_when_cap_is_exhausted(tmp_path):
    budget = AIBudget(100, tmp_path / "ai.db", FixedDate(date(2026, 11, 14)))
    reservation = budget.reserve(100)
    budget.settle(reservation, 100)
    with pytest.raises(AIBudgetExceededError):
        budget.reserve(0.01)


def test_only_allowlisted_research_tasks_are_accepted():
    assert validate_ai_task("explain_signal") == "EXPLAIN_SIGNAL"
    with pytest.raises(ValueError, match="not permitted"):
        validate_ai_task("PLACE_ORDER")


def test_research_response_contract():
    result = validate_research_response({
        "summary": "Trend is positive but momentum is weakening.",
        "evidence_refs": ["signal:INFY:2026-11-13"],
        "risks": ["MACD histogram is negative."],
        "uncertainties": ["Historical data may be delayed."],
    })
    assert isinstance(result, AIResearchBrief)
    assert result.action == "RESEARCH_ONLY"
    assert result.evidence_refs == ("signal:INFY:2026-11-13",)


@pytest.mark.parametrize("payload", [
    {"summary": "x", "order": {"symbol": "INFY"}},
    {"summary": "x", "quantity_to_trade": 5},
    {"summary": "x", "execute": True},
    {"summary": "x", "action": "APPROVE_ORDER"},
    {"summary": ""},
    {"summary": "x", "risks": "not-a-list"},
])
def test_unsafe_or_malformed_ai_responses_are_rejected(payload):
    with pytest.raises(ValueError):
        validate_research_response(payload)


def test_research_context_accepts_only_research_only_signals():
    signal = {
        "symbol": "INFY",
        "strategy": "SWING",
        "direction": "NO_TRADE",
        "research_only": True,
    }
    context = build_research_context([signal], {"market_regime": "NEUTRAL"})
    assert context["purpose"] == "RESEARCH_ONLY"
    assert context["execution_authority"] is False
    assert context["risk_override_authority"] is False

    with pytest.raises(ValueError, match="research-only"):
        build_research_context([{**signal, "research_only": False}])
