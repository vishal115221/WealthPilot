"""Safe, declarative strategy proposal records for the WealthPilot Strategy Lab.

A proposal describes a research hypothesis and parameter set. It is not
executable strategy code and cannot be sent directly to an order workflow.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re
from typing import Any


ALLOWED_FAMILIES = {
    "trend_following",
    "breakout",
    "pullback",
    "mean_reversion",
    "sector_relative_strength",
    "volatility_breakout",
}
ALLOWED_TIMEFRAMES = {"daily"}
ALLOWED_UNIVERSES = {"NSE_EQUITY"}
MAX_PARAMETERS = 40
MAX_TEXT_LENGTH = 2000
_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{2,79}$")


@dataclass(frozen=True)
class StrategyProposal:
    """Immutable, non-executable strategy research proposal."""

    name: str
    hypothesis: str
    family: str
    timeframe: str
    universe: str
    parameters: dict[str, Any]
    rationale: str = ""

    def to_record(self) -> dict[str, Any]:
        """Return canonical metadata including a content-derived version ID."""
        validate_strategy_proposal(self)
        payload = {
            "name": self.name.strip(),
            "hypothesis": self.hypothesis.strip(),
            "family": self.family,
            "timeframe": self.timeframe,
            "universe": self.universe,
            "parameters": _canonical_value(self.parameters),
            "rationale": self.rationale.strip(),
            "execution_mode": "NON_EXECUTABLE_RESEARCH_SPEC",
            "status": "PROPOSED",
            "research_only": True,
            "live_trading_approved": False,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        payload["version_id"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return payload


def validate_strategy_proposal(proposal: StrategyProposal) -> None:
    """Reject unsafe, unsupported or ambiguous proposal metadata."""
    if not isinstance(proposal, StrategyProposal):
        raise TypeError("proposal must be a StrategyProposal.")
    if not isinstance(proposal.name, str) or not _NAME_PATTERN.fullmatch(proposal.name.strip()):
        raise ValueError("name must be 3-80 safe characters.")
    for field_name, value in (
        ("hypothesis", proposal.hypothesis),
        ("rationale", proposal.rationale),
    ):
        if not isinstance(value, str):
            raise ValueError(f"{field_name} must be text.")
        if field_name == "hypothesis" and not value.strip():
            raise ValueError("hypothesis cannot be empty.")
        if len(value) > MAX_TEXT_LENGTH:
            raise ValueError(f"{field_name} exceeds {MAX_TEXT_LENGTH} characters.")
    if proposal.family not in ALLOWED_FAMILIES:
        raise ValueError("Unsupported strategy family.")
    if proposal.timeframe not in ALLOWED_TIMEFRAMES:
        raise ValueError("Only the daily timeframe is currently supported.")
    if proposal.universe not in ALLOWED_UNIVERSES:
        raise ValueError("Only the NSE_EQUITY universe is currently supported.")
    if not isinstance(proposal.parameters, dict):
        raise ValueError("parameters must be a dictionary.")
    if len(proposal.parameters) > MAX_PARAMETERS:
        raise ValueError(f"parameters cannot contain more than {MAX_PARAMETERS} entries.")
    _canonical_value(proposal.parameters)


def _canonical_value(value: Any, depth: int = 0) -> Any:
    """Allow only bounded JSON primitives/containers; reject code and objects."""
    if depth > 5:
        raise ValueError("parameters nesting exceeds the supported depth.")
    if value is None or isinstance(value, (str, bool, int)):
        if isinstance(value, str) and len(value) > 200:
            raise ValueError("parameter strings cannot exceed 200 characters.")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("parameter numbers must be finite.")
        return value
    if isinstance(value, list):
        if len(value) > 100:
            raise ValueError("parameter lists cannot contain more than 100 items.")
        return [_canonical_value(item, depth + 1) for item in value]
    if isinstance(value, dict):
        if len(value) > MAX_PARAMETERS:
            raise ValueError("nested parameter objects are too large.")
        clean = {}
        for key, item in value.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,49}", key):
                raise ValueError("parameter keys must be simple identifiers.")
            clean[key] = _canonical_value(item, depth + 1)
        return clean
    raise ValueError("parameters may contain only JSON-safe primitive values and containers.")
