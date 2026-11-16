"""Safety policy and response contract for WealthPilot's AI research layer.

The AI layer is advisory only. Deterministic scanners, risk controls and paper
execution remain authoritative. No AI output can authorize or execute an order.
"""

from dataclasses import dataclass
from typing import Any


AI_ALLOWED_TASKS = frozenset({
    "EXPLAIN_SIGNAL",
    "SUMMARIZE_MARKET_CONTEXT",
    "COMPARE_RESEARCH_CANDIDATES",
    "SUMMARIZE_RISK",
    "ANSWER_GENERAL_QUESTION",
})
AI_FORBIDDEN_CAPABILITIES = frozenset({
    "PLACE_ORDER",
    "APPROVE_ORDER",
    "CHANGE_RISK_LIMITS",
    "CHANGE_POSITION_SIZE",
    "ENABLE_LIVE_TRADING",
})
FORBIDDEN_RESPONSE_FIELDS = frozenset({
    "order", "order_id", "quantity_to_trade", "broker_instruction",
    "execute", "execution_instruction", "live_trade",
})


@dataclass(frozen=True)
class AIResearchBrief:
    """Validated research-only output from an AI provider."""

    summary: str
    evidence_refs: tuple[str, ...]
    risks: tuple[str, ...]
    uncertainties: tuple[str, ...]
    action: str = "RESEARCH_ONLY"


def validate_ai_task(task):
    normalized = str(task).strip().upper()
    if normalized not in AI_ALLOWED_TASKS:
        raise ValueError("AI task is not permitted by the WealthPilot policy.")
    return normalized


def validate_research_response(payload: Any) -> AIResearchBrief:
    """Validate provider JSON and reject any order/execution-shaped output."""
    if not isinstance(payload, dict):
        raise ValueError("AI response must be a JSON object.")
    forbidden = FORBIDDEN_RESPONSE_FIELDS.intersection(
        str(key).strip().lower() for key in payload
    )
    if forbidden:
        raise ValueError("AI response contains forbidden execution fields.")
    if payload.get("action", "RESEARCH_ONLY") != "RESEARCH_ONLY":
        raise ValueError("AI response must remain research-only.")

    summary = payload.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("AI response requires a non-empty summary.")

    def text_tuple(field):
        values = payload.get(field, [])
        if not isinstance(values, list) or any(
            not isinstance(item, str) or not item.strip() for item in values
        ):
            raise ValueError(f"AI response field '{field}' must be a list of non-empty strings.")
        return tuple(values)

    return AIResearchBrief(
        summary=summary.strip(),
        evidence_refs=text_tuple("evidence_refs"),
        risks=text_tuple("risks"),
        uncertainties=text_tuple("uncertainties"),
    )


def build_research_context(signals, market_context=None):
    """Create a bounded, read-only context from normalized research signals."""
    if not isinstance(signals, (list, tuple)):
        raise TypeError("signals must be a list or tuple.")
    serialized = []
    for signal in signals:
        item = signal.to_dict() if hasattr(signal, "to_dict") else signal
        if not isinstance(item, dict):
            raise TypeError("Each research signal must be a StrategySignal or dict.")
        if item.get("research_only") is not True:
            raise ValueError("Only research-only strategy signals may enter AI context.")
        if item.get("direction") not in ("LONG", "NO_TRADE"):
            raise ValueError("Unsupported signal direction in AI context.")
        serialized.append(dict(item))
    if market_context is not None and not isinstance(market_context, dict):
        raise TypeError("market_context must be a dictionary.")
    return {
        "purpose": "RESEARCH_ONLY",
        "signals": serialized,
        "market_context": dict(market_context or {}),
        "execution_authority": False,
        "risk_override_authority": False,
    }
