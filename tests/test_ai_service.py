from datetime import date

import pytest

from ai_layer.budget import ProjectBudget, ProjectBudgetExceededError
from config.capabilities import set_capability_enabled, CapabilityDisabledError
from ai_layer.service import (
    AIProviderNotConfiguredError,
    AIResearchService,
    AIServiceDisabledError,
    ProviderResult,
)


class FixedDate:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class FakeProvider:
    def __init__(self, result=None, error=None):
        self.result = result or ProviderResult(
            payload={
                "summary": "Signal is positive but requires confirmation.",
                "evidence_refs": ["INFY"],
                "risks": ["Momentum is weakening."],
                "uncertainties": ["Historical data may be delayed."],
            },
            actual_cost_inr=2.50,
        )
        self.error = error
        self.calls = []

    def generate(self, task, context, max_output_tokens):
        self.calls.append((task, context, max_output_tokens))
        if self.error:
            raise self.error
        return self.result


def make_budget(tmp_path):
    return ProjectBudget(3000, {
        "AI": 1000, "MARKET_DATA": 1000, "HOSTING": 500, "MISC": 500
    }, tmp_path / "project.db", FixedDate(date(2026, 11, 14)))


def signal():
    return {
        "symbol": "INFY",
        "strategy": "SWING",
        "direction": "LONG",
        "score": 80,
        "score_coverage": 100,
        "research_only": True,
    }


def test_service_is_disabled_by_default_and_sends_no_request(tmp_path):
    provider = FakeProvider()
    service = AIResearchService(make_budget(tmp_path), provider=provider)
    with pytest.raises(AIServiceDisabledError):
        service.analyze("EXPLAIN_SIGNAL", [signal()], 5)
    assert provider.calls == []
    assert make_budget(tmp_path).snapshot()["spent_inr"] == 0


def test_service_requires_provider_before_reserving_budget(tmp_path):
    budget = make_budget(tmp_path)
    service = AIResearchService(budget, enabled=True)
    with pytest.raises(AIProviderNotConfiguredError):
        service.analyze("EXPLAIN_SIGNAL", [signal()], 5)
    assert budget.snapshot()["reserved_inr"] == 0


def test_service_sends_allowlisted_context_and_settles_actual_cost(tmp_path):
    budget = make_budget(tmp_path)
    provider = FakeProvider()
    service = AIResearchService(
        budget, provider=provider, enabled=True, max_output_tokens=400
    )
    result = service.analyze(
        "explain_signal",
        [signal()],
        estimated_cost_inr=5,
        market_context={"market_regime": "NEUTRAL"},
    )

    assert result.brief.summary.startswith("Signal is positive")
    assert result.provider_cost_inr == 2.50
    assert result.budget_snapshot["spent_inr"] == 2.50
    assert result.budget_snapshot["reserved_inr"] == 0
    task, context, token_limit = provider.calls[0]
    assert task == "EXPLAIN_SIGNAL"
    assert context["execution_authority"] is False
    assert token_limit == 400


def test_service_blocks_over_budget_before_provider_call(tmp_path):
    budget = make_budget(tmp_path)
    provider = FakeProvider()
    service = AIResearchService(budget, provider=provider, enabled=True)
    with pytest.raises(ProjectBudgetExceededError):
        service.analyze("EXPLAIN_SIGNAL", [signal()], 3000.01)
    assert provider.calls == []


def test_service_releases_reservation_if_provider_fails_before_billing(tmp_path):
    budget = make_budget(tmp_path)
    provider = FakeProvider(error=RuntimeError("connection failed before request"))
    service = AIResearchService(budget, provider=provider, enabled=True)
    with pytest.raises(RuntimeError, match="connection failed"):
        service.analyze("EXPLAIN_SIGNAL", [signal()], 5)
    snapshot = budget.snapshot()
    assert snapshot["reserved_inr"] == 0
    assert snapshot["spent_inr"] == 0


def test_service_rejects_unsafe_provider_output_after_settling_usage(tmp_path):
    budget = make_budget(tmp_path)
    provider = FakeProvider(result=ProviderResult(
        payload={"summary": "Unsafe", "order": {"symbol": "INFY"}},
        actual_cost_inr=1,
    ))
    service = AIResearchService(budget, provider=provider, enabled=True)
    with pytest.raises(ValueError, match="forbidden"):
        service.analyze("EXPLAIN_SIGNAL", [signal()], 5)
    snapshot = budget.snapshot()
    assert snapshot["spent_inr"] == 1
    assert snapshot["reserved_inr"] == 0


def test_service_rejects_provider_cost_above_reservation_but_records_it(tmp_path):
    budget = make_budget(tmp_path)
    provider = FakeProvider(result=ProviderResult(
        payload={"summary": "Research only.", "evidence_refs": [], "risks": [], "uncertainties": []},
        actual_cost_inr=6,
    ))
    service = AIResearchService(budget, provider=provider, enabled=True)
    result = service.analyze("EXPLAIN_SIGNAL", [signal()], 5)
    assert result.budget_snapshot["spent_inr"] == 6
    assert result.budget_snapshot["remaining_inr"] == 2994


def test_service_rejects_invalid_token_limit(tmp_path):
    with pytest.raises(ValueError, match="max_output_tokens"):
        AIResearchService(make_budget(tmp_path), max_output_tokens=0)



def test_service_uses_streaming_provider_when_callback_is_supplied(tmp_path):
    class StreamingProvider(FakeProvider):
        def generate_stream(self, task, context, max_output_tokens, on_token):
            self.calls.append((task, context, max_output_tokens))
            on_token("partial ")
            on_token("answer")
            return self.result

    budget = make_budget(tmp_path)
    provider = StreamingProvider()
    service = AIResearchService(budget, provider=provider, enabled=True)
    received = []
    result = service.analyze(
        "EXPLAIN_SIGNAL", [signal()], 5, on_token=received.append
    )
    assert received == ["partial ", "answer"]
    assert result.brief.summary.startswith("Signal is positive")



def test_disabled_ai_capability_blocks_provider_call_and_budget_reservation(tmp_path):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("ai.assistant", False, db_path=capability_db)
    budget = make_budget(tmp_path)
    provider = FakeProvider()
    service = AIResearchService(
        budget, provider=provider, enabled=True,
        capability_db_path=capability_db,
    )

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        service.analyze("EXPLAIN_SIGNAL", [signal()], 5)

    assert provider.calls == []
    assert budget.snapshot()["reserved_inr"] == 0
    assert budget.snapshot()["spent_inr"] == 0



def test_disabled_opportunity_reports_blocks_report_task(tmp_path):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("ai.opportunity_reports", False, db_path=capability_db)
    budget = make_budget(tmp_path)
    provider = FakeProvider()
    service = AIResearchService(
        budget, provider=provider, enabled=True,
        capability_db_path=capability_db,
    )

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        service.analyze(
            "COMPARE_RESEARCH_CANDIDATES", [], 5,
            market_context={"market_wide_candidates": []},
        )

    assert provider.calls == []
    assert budget.snapshot()["reserved_inr"] == 0



def test_disabled_intraday_blocks_market_wide_ai_opportunity_report(tmp_path):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=capability_db)
    budget = make_budget(tmp_path)
    provider = FakeProvider()
    service = AIResearchService(
        budget, provider=provider, enabled=True,
        capability_db_path=capability_db,
    )

    with pytest.raises(CapabilityDisabledError, match="strategy.intraday"):
        service.analyze(
            "COMPARE_RESEARCH_CANDIDATES", [], 5,
            market_context={"market_wide_candidates": [{"symbol": "INFY"}]},
        )

    assert provider.calls == []
    assert budget.snapshot()["reserved_inr"] == 0
    assert budget.snapshot()["spent_inr"] == 0



def test_swing_only_opportunity_report_does_not_require_intraday(tmp_path):
    from scanner.strategy_contract import StrategySignal

    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=capability_db)
    provider = FakeProvider()
    service = AIResearchService(
        make_budget(tmp_path), provider=provider, enabled=True,
        capability_db_path=capability_db,
    )
    swing_signal = StrategySignal(
        symbol="INFY", strategy="SWING", direction="LONG", timeframe="1d",
        score=80, score_coverage=100, as_of="2026-11-20",
        data_source="Zerodha Kite historical candles",
        entry_price=1500, stop_loss=1460, target_1=1580,
        rationale=("Trend alignment",),
    )
    result = service.analyze(
        "COMPARE_RESEARCH_CANDIDATES",
        [swing_signal],
        estimated_cost_inr=5,
        market_context={"strategy_candidates": [{"symbol": "INFY", "horizon": "SWING"}]},
    )
    assert result.brief.summary.startswith("Signal is positive")
    assert provider.calls[0][0] == "COMPARE_RESEARCH_CANDIDATES"


def test_swing_opportunity_report_is_blocked_when_swing_is_disabled(tmp_path):
    from scanner.strategy_contract import StrategySignal

    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.swing", False, db_path=capability_db)
    provider = FakeProvider()
    budget = make_budget(tmp_path)
    service = AIResearchService(
        budget, provider=provider, enabled=True,
        capability_db_path=capability_db,
    )
    swing_signal = StrategySignal(
        symbol="INFY", strategy="SWING", direction="LONG", timeframe="1d",
        score=80, score_coverage=100, as_of="2026-11-20",
        data_source="Zerodha Kite historical candles",
        entry_price=1500, stop_loss=1460, target_1=1580,
        rationale=("Trend alignment",),
    )
    with pytest.raises(CapabilityDisabledError, match="strategy.swing"):
        service.analyze(
            "COMPARE_RESEARCH_CANDIDATES",
            [swing_signal],
            estimated_cost_inr=5,
            market_context={"strategy_candidates": [{"symbol": "INFY", "horizon": "SWING"}]},
        )
    assert provider.calls == []
    assert budget.snapshot()["reserved_inr"] == 0
