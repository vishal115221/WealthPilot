"""Validated instrument metadata for multi-style WealthPilot paper trading.

This module is deliberately model-only: it does not fetch market data, mutate
capability readiness, or call any broker order endpoint. Derivative execution
must use this contract identity rather than treating lots as cash-equity shares.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal


InstrumentKind = Literal["CASH", "FUTURE", "OPTION"]
PaperStrategy = Literal["INTRADAY", "SWING", "FUTURES", "OPTIONS"]
HoldingStyle = Literal["INTRADAY", "SWING"]
OptionRight = Literal["CALL", "PUT"]


def _positive_decimal(value, field_name: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field_name} must be a valid number.") from None
    if not result.is_finite() or result <= 0:
        raise ValueError(f"{field_name} must be finite and positive.")
    return result


@dataclass(frozen=True)
class PaperInstrument:
    """Canonical identity and trading constraints for a paper instrument."""

    symbol: str
    exchange: str
    kind: InstrumentKind
    strategy: PaperStrategy
    lot_size: int = 1
    tick_size: Decimal = Decimal("0.05")
    underlying: str | None = None
    expiry: date | None = None
    strike: Decimal | None = None
    option_right: OptionRight | None = None
    holding_style: HoldingStyle = "SWING"

    def __post_init__(self) -> None:
        symbol = str(self.symbol).strip().upper()
        exchange = str(self.exchange).strip().upper()
        kind = str(self.kind).strip().upper()
        strategy = str(self.strategy).strip().upper()
        holding_style = str(self.holding_style).strip().upper()
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "exchange", exchange)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "strategy", strategy)
        object.__setattr__(self, "holding_style", holding_style)

        if not symbol or not exchange:
            raise ValueError("Instrument symbol and exchange are required.")
        if kind not in {"CASH", "FUTURE", "OPTION"}:
            raise ValueError("kind must be CASH, FUTURE or OPTION.")
        if strategy not in {"INTRADAY", "SWING", "FUTURES", "OPTIONS"}:
            raise ValueError("Unsupported paper strategy.")
        if holding_style not in {"INTRADAY", "SWING"}:
            raise ValueError("holding_style must be INTRADAY or SWING.")
        if not isinstance(self.lot_size, int) or isinstance(self.lot_size, bool) or self.lot_size <= 0:
            raise ValueError("lot_size must be a positive integer.")
        tick = _positive_decimal(self.tick_size, "tick_size")
        object.__setattr__(self, "tick_size", tick)

        if kind == "CASH":
            if exchange != "NSE" or strategy not in {"INTRADAY", "SWING"}:
                raise ValueError("Cash instruments currently support NSE INTRADAY or SWING only.")
            if self.lot_size != 1:
                raise ValueError("NSE cash-equity instruments must use lot_size=1.")
            if any(value is not None for value in (self.expiry, self.strike, self.option_right)):
                raise ValueError("Cash instruments cannot have derivative contract fields.")
        else:
            if exchange != "NFO":
                raise ValueError("NSE derivatives must use exchange NFO.")
            if strategy != ("FUTURES" if kind == "FUTURE" else "OPTIONS"):
                raise ValueError("Derivative kind and strategy must match.")
            if not self.underlying or not str(self.underlying).strip():
                raise ValueError("Derivative underlying is required.")
            if not isinstance(self.expiry, date):
                raise ValueError("Derivative expiry must be a date.")
            if self.lot_size <= 1:
                raise ValueError("Derivative lot_size must be greater than one.")
            if kind == "FUTURE":
                if self.strike is not None or self.option_right is not None:
                    raise ValueError("Futures cannot have option strike or right fields.")
            else:
                if self.strike is None:
                    raise ValueError("Options require a strike.")
                object.__setattr__(self, "strike", _positive_decimal(self.strike, "strike"))
                if self.option_right not in {"CALL", "PUT"}:
                    raise ValueError("Options require option_right CALL or PUT.")

    @property
    def contract_key(self) -> str:
        """Stable key that keeps expiries/strikes/rights as distinct positions."""
        if self.kind == "CASH":
            return f"{self.exchange}:{self.symbol}"
        base = f"{self.exchange}:{self.symbol}:{self.expiry.isoformat()}"
        if self.kind == "FUTURE":
            return base
        return f"{base}:{self.strike}:{self.option_right}"

    def validate_lot_quantity(self, lots: int) -> int:
        """Return exchange units for a positive whole number of lots."""
        if not isinstance(lots, int) or isinstance(lots, bool) or lots <= 0:
            raise ValueError("lots must be a positive integer.")
        return lots * self.lot_size

    def validate_price(self, price) -> Decimal:
        """Require a positive price aligned to the contract tick size."""
        value = _positive_decimal(price, "price")
        ticks = value / self.tick_size
        if ticks != ticks.to_integral_value():
            raise ValueError(
                f"price must align to tick_size {self.tick_size}."
            )
        return value
