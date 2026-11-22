"""Provider-neutral orchestration for research-only AI requests.

No concrete paid provider is implemented here. AI spend is reserved against
the AI category of the single shared WealthPilot project budget.
"""
from dataclasses import dataclass
from typing import Protocol

from ai_layer.budget import ProjectBudget
from config.capabilities import require_capability
from ai_layer.policy import (
    AIResearchBrief,
    build_research_context,
    validate_ai_task,
    validate_research_response,
)


class AIServiceDisabledError(RuntimeError):
    """Raised when AI usage has not been explicitly enabled."""


class AIProviderNotConfiguredError(RuntimeError):
    """Raised when no provider adapter has been supplied."""


@dataclass(frozen=True)
class ProviderResult:
    payload: dict
    actual_cost_inr: float


class AIProvider(Protocol):
    def generate(self, task: str, context: dict,
                 max_output_tokens: int) -> ProviderResult:
        """Return structured output and actual billed usage."""


@dataclass(frozen=True)
class AIServiceResult:
    brief: AIResearchBrief
    budget_snapshot: dict
    provider_cost_inr: float


class AIResearchService:
    """Budget-gated, allowlisted, research-only provider orchestration."""

    def __init__(self, budget: ProjectBudget, provider: AIProvider | None = None,
                 enabled: bool = False, max_output_tokens: int = 600,
                 capability_db_path=None):
        if not isinstance(max_output_tokens, int) or isinstance(max_output_tokens, bool) or not 1 <= max_output_tokens <= 2000:
            raise ValueError("max_output_tokens must be an integer from 1 to 2000.")
        self.budget = budget
        self.provider = provider
        self.enabled = enabled
        self.max_output_tokens = max_output_tokens
        self.capability_db_path = capability_db_path

    def analyze(self, task: str, signals, estimated_cost_inr,
                market_context=None, on_token=None) -> AIServiceResult:
        normalized_task = validate_ai_task(task)
        if not self.enabled:
            raise AIServiceDisabledError(
                "AI is disabled. Enable it explicitly after configuring a provider."
            )
        capability_kwargs = {} if self.capability_db_path is None else {"db_path": self.capability_db_path}
        require_capability("ai.assistant", **capability_kwargs)
        if normalized_task == "COMPARE_RESEARCH_CANDIDATES":
            require_capability("ai.opportunity_reports", **capability_kwargs)
            signal_horizons = {
                (signal.get("strategy") if isinstance(signal, dict)
                 else getattr(signal, "strategy", None))
                for signal in signals
            }
            signal_horizons.discard(None)
            if not signal_horizons and isinstance(market_context, dict):
                strategy_candidates = market_context.get("strategy_candidates", [])
                for candidate in strategy_candidates:
                    if isinstance(candidate, dict) and candidate.get("horizon"):
                        signal_horizons.add(candidate["horizon"])
                if not signal_horizons and "market_wide_candidates" in market_context:
                    signal_horizons.add("INTRADAY")
            for horizon in sorted(signal_horizons):
                capability_id = {
                    "SWING": "strategy.swing",
                    "INTRADAY": "strategy.intraday",
                }.get(horizon)
                if capability_id is None:
                    raise ValueError("AI comparison received an unsupported strategy horizon.")
                require_capability(capability_id, **capability_kwargs)
        if self.provider is None:
            raise AIProviderNotConfiguredError(
                "No AI provider adapter is configured; no request was sent."
            )

        context = build_research_context(signals, market_context)
        reservation_id = self.budget.reserve("AI", estimated_cost_inr)
        try:
            stream_method = getattr(self.provider, "generate_stream", None)
            if on_token is not None and callable(stream_method):
                provider_result = stream_method(
                    task=normalized_task,
                    context=context,
                    max_output_tokens=self.max_output_tokens,
                    on_token=on_token,
                )
            else:
                provider_result = self.provider.generate(
                    task=normalized_task,
                    context=context,
                    max_output_tokens=self.max_output_tokens,
                )
        except Exception:
            # Adapters may raise only when they know the request was not billed.
            self.budget.release(reservation_id)
            raise

        if not isinstance(provider_result, ProviderResult):
            # Unknown billing is not released; fail closed and retain reservation.
            raise TypeError(
                "Provider must return ProviderResult with actual usage cost; "
                "budget reservation retained."
            )

        snapshot = self.budget.settle(
            reservation_id, provider_result.actual_cost_inr
        )
        brief = validate_research_response(provider_result.payload)
        return AIServiceResult(
            brief=brief,
            budget_snapshot=snapshot,
            provider_cost_inr=provider_result.actual_cost_inr,
        )
