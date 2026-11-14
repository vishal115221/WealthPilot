from datetime import date

import pytest

from ai_layer.budget import (
    ProjectBudget,
    ProjectBudgetExceededError,
)


class FixedDate:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def make_budget(tmp_path, today=None):
    return ProjectBudget(
        monthly_budget_inr=3000,
        category_budgets_inr={
            "AI": 1000,
            "MARKET_DATA": 1000,
            "HOSTING": 500,
            "MISC": 500,
        },
        db_path=tmp_path / "project.db",
        today_provider=today or FixedDate(date(2026, 11, 14)),
    )


def test_global_and_category_budgets_start_at_configured_caps(tmp_path):
    snapshot = make_budget(tmp_path).snapshot()
    assert snapshot["monthly_budget_inr"] == 3000
    assert snapshot["remaining_inr"] == 3000
    assert snapshot["categories"]["AI"]["monthly_budget_inr"] == 1000
    assert snapshot["categories"]["HOSTING"]["monthly_budget_inr"] == 500


def test_category_caps_cannot_exceed_global_cap(tmp_path):
    with pytest.raises(ValueError, match="cannot exceed"):
        ProjectBudget(
            3000, {"AI": 2000, "MARKET_DATA": 1500},
            tmp_path / "invalid.db",
        )


def test_ai_reservation_respects_category_sub_limit(tmp_path):
    budget = make_budget(tmp_path)
    reservation = budget.reserve("AI", 900)
    with pytest.raises(ProjectBudgetExceededError, match="AI category"):
        budget.reserve("AI", 100.01)
    budget.release(reservation)


def test_all_categories_share_one_global_cap(tmp_path):
    budget = ProjectBudget(
        3000,
        {"AI": 1500, "MARKET_DATA": 1500},
        tmp_path / "shared.db",
    )
    ai = budget.reserve("AI", 1500)
    data = budget.reserve("MARKET_DATA", 1500)
    with pytest.raises(ProjectBudgetExceededError, match="Global"):
        budget.reserve("AI", 0.01)
    budget.release(ai)
    budget.release(data)


def test_record_expense_counts_toward_global_and_category_caps(tmp_path):
    budget = make_budget(tmp_path)
    snapshot = budget.record_expense("HOSTING", 200, "Monthly server")
    assert snapshot["spent_inr"] == 200
    assert snapshot["categories"]["HOSTING"]["spent_inr"] == 200
    with pytest.raises(ProjectBudgetExceededError, match="HOSTING category"):
        budget.record_expense("HOSTING", 300.01, "Extra hosting")


def test_settlement_records_actual_cost_even_when_above_estimate(tmp_path):
    budget = make_budget(tmp_path)
    reservation = budget.reserve("AI", 5)
    snapshot = budget.settle(reservation, 6)
    assert snapshot["spent_inr"] == 6
    assert snapshot["categories"]["AI"]["spent_inr"] == 6
    assert snapshot["reserved_inr"] == 0


def test_unknown_category_and_empty_description_are_rejected(tmp_path):
    budget = make_budget(tmp_path)
    with pytest.raises(ValueError, match="Unknown"):
        budget.reserve("OTHER", 1)
    with pytest.raises(ValueError, match="non-empty"):
        budget.record_expense("MISC", 1, " ")


def test_project_budget_resets_by_calendar_month(tmp_path):
    current = FixedDate(date(2026, 11, 30))
    budget = make_budget(tmp_path, current)
    budget.record_expense("AI", 100, "November usage")
    current.value = date(2026, 12, 1)
    snapshot = budget.snapshot()
    assert snapshot["month"] == "2026-12"
    assert snapshot["spent_inr"] == 0
    assert snapshot["remaining_inr"] == 3000
