"""Mode-aware execution gateway.

The gateway defines one application boundary for Paper and future Live adapters.
Only Paper is currently registered. Live requests fail closed. Enabling Live
requires separately reviewed configuration, capability readiness, a broker
adapter, and integration tests.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol


class ExecutionMode(str, Enum):
    PAPER = "PAPER"
    LIVE = "LIVE"


class ExecutionGatewayError(RuntimeError):
    """Base error for execution routing failures."""


class LiveExecutionDisabledError(ExecutionGatewayError):
    """Raised whenever Live execution is requested before explicit release."""


class ExecutionAdapterUnavailableError(ExecutionGatewayError):
    """Raised when no adapter is registered for the requested mode."""


@dataclass(frozen=True)
class ExecutionRequest:
    """Immutable request envelope shared by execution adapters."""

    proposal_id: str
    asset_class: str
    context: dict[str, Any]


class ExecutionAdapter(Protocol):
    def execute(self, request: ExecutionRequest) -> dict[str, Any]:
        """Execute through the adapter's mandatory safety controls."""


class ExecutionGateway:
    """Route approved proposal requests through a mode-specific adapter.

    Live is hard-disabled at this layer in this release. The constructor
    intentionally accepts no Live adapter; a future Live implementation must
    arrive in a separately reviewed change with explicit authorization gates.
    """

    def __init__(self, *, paper_adapter: ExecutionAdapter):
        if paper_adapter is None:
            raise ValueError("A Paper execution adapter is required.")
        self._adapters = {ExecutionMode.PAPER: paper_adapter}

    def execute(self, mode: ExecutionMode | str, request: ExecutionRequest) -> dict[str, Any]:
        try:
            selected_mode = (
                mode if isinstance(mode, ExecutionMode)
                else ExecutionMode(str(mode).strip().upper())
            )
        except (ValueError, AttributeError):
            raise ExecutionGatewayError("Unknown execution mode; request blocked.") from None

        if selected_mode is ExecutionMode.LIVE:
            raise LiveExecutionDisabledError(
                "Live execution is disabled and no Live adapter is available."
            )

        adapter = self._adapters.get(selected_mode)
        if adapter is None:
            raise ExecutionAdapterUnavailableError(
                f"No {selected_mode.value} execution adapter is registered."
            )
        result = adapter.execute(request)
        if not isinstance(result, dict):
            raise ExecutionGatewayError(
                "Execution adapter returned an invalid result; manual reconciliation required."
            )
        return result
