"""Shared, research-only signal contract for WealthPilot strategies.

Signals describe candidate setups; they never submit or approve broker orders.
The current contract intentionally supports long-only NSE cash equities.
"""

from dataclasses import asdict, dataclass
from math import isfinite
from typing import Literal


StrategyName = Literal["INTRADAY", "SWING"]
SignalDirection = Literal["LONG", "NO_TRADE"]


@dataclass(frozen=True)
class StrategySignal:
    """Normalized output produced by an intraday or swing strategy."""

    symbol: str
    strategy: StrategyName
    direction: SignalDirection
    timeframe: str
    score: int
    score_coverage: int
    as_of: str
    data_source: str
    entry_price: float | None = None
    stop_loss: float | None = None
    target_1: float | None = None
    target_2: float | None = None
    rationale: tuple[str, ...] = ()
    risk_flags: tuple[str, ...] = ()
    research_only: bool = True

    def __post_init__(self) -> None:
        for field_name in ("symbol", "timeframe", "as_of", "data_source"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string.")

        if self.strategy not in ("INTRADAY", "SWING"):
            raise ValueError("Unsupported strategy.")

        if self.direction not in ("LONG", "NO_TRADE"):
            raise ValueError("Unsupported direction.")

        if not isinstance(self.score, int) or isinstance(self.score, bool):
            raise ValueError("Score must be an integer.")
        if not 0 <= self.score <= 100:
            raise ValueError("Score must be between 0 and 100.")

        if (
            not isinstance(self.score_coverage, int)
            or isinstance(self.score_coverage, bool)
            or not 0 <= self.score_coverage <= 100
        ):
            raise ValueError("Score coverage must be an integer from 0 to 100.")

        if self.research_only is not True:
            raise ValueError("Strategy signals must remain research-only.")

        prices = {
            "entry_price": self.entry_price,
            "stop_loss": self.stop_loss,
            "target_1": self.target_1,
            "target_2": self.target_2,
        }
        for name, value in prices.items():
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be numeric.")
            if not isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive.")

        if (self.entry_price is None) != (self.stop_loss is None):
            raise ValueError("Entry and stop loss must be supplied together.")

        if self.direction == "LONG" and self.entry_price is None:
            raise ValueError("LONG signals require entry and stop prices.")

        if self.entry_price is not None:
            if self.stop_loss >= self.entry_price:
                raise ValueError("Stop loss must be below entry for long trades.")
            if self.target_1 is not None and self.target_1 <= self.entry_price:
                raise ValueError("Target 1 must be above entry.")
            if self.target_2 is not None and self.target_2 <= self.entry_price:
                raise ValueError("Target 2 must be above entry.")
            if (
                self.target_1 is not None
                and self.target_2 is not None
                and self.target_2 < self.target_1
            ):
                raise ValueError("Target 2 cannot be below Target 1.")

        for field_name in ("rationale", "risk_flags"):
            values = getattr(self, field_name)
            if not isinstance(values, tuple):
                raise ValueError(f"{field_name} must be a tuple.")
            if any(not isinstance(item, str) or not item.strip() for item in values):
                raise ValueError(f"{field_name} entries must be non-empty strings.")

    def to_dict(self) -> dict:
        """Return a plain dictionary suitable for API and dashboard serialization."""
        return asdict(self)
