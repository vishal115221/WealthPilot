"""Canonical instrument metadata shared across WealthPilot markets."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum


class Market(str, Enum):
    INDIA = "INDIA"
    US = "US"


class AssetClass(str, Enum):
    EQUITY = "EQUITY"
    INDEX = "INDEX"
    COMMODITY = "COMMODITY"
    CURRENCY = "CURRENCY"


class InstrumentType(str, Enum):
    SPOT = "SPOT"
    FUTURE = "FUTURE"
    OPTION = "OPTION"


class OptionType(str, Enum):
    CALL = "CALL"
    PUT = "PUT"


def _positive_decimal(value, field_name):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a valid number.") from exc

    if not result.is_finite() or result <= 0:
        raise ValueError(f"{field_name} must be greater than zero.")

    return result


def _optional_enum(value, enum_type, field_name):
    if value is None or isinstance(value, enum_type):
        return value
    try:
        return enum_type(str(value).strip().upper())
    except ValueError as exc:
        choices = ", ".join(item.value for item in enum_type)
        raise ValueError(
            f"{field_name} must be one of: {choices}."
        ) from exc


@dataclass(frozen=True)
class Instrument:
    """Validated, provider-independent description of one tradable contract.

    `instrument_id` is WealthPilot's stable internal identity. Provider
    symbols/tokens are optional external identifiers and must not be used as
    the sole identity because they can differ between data vendors.
    """

    instrument_id: str
    symbol: str
    market: Market
    exchange: str
    segment: str
    asset_class: AssetClass
    instrument_type: InstrumentType
    currency: str
    timezone: str
    tick_size: Decimal
    lot_size: int = 1
    contract_multiplier: Decimal = Decimal("1")
    expiry: date | None = None
    strike: Decimal | None = None
    option_type: OptionType | None = None
    underlying_symbol: str | None = None
    provider_symbol: str | None = None
    provider_token: str | None = None
    active: bool = True
    company_name: str | None = None

    def __post_init__(self):
        for field_name in ("instrument_id", "symbol", "exchange", "segment",
                           "currency", "timezone"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} is required.")
            object.__setattr__(self, field_name, value.strip())

        for field_name in ("provider_symbol", "provider_token",
                           "underlying_symbol", "company_name"):
            value = getattr(self, field_name)
            if value is not None:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{field_name} must be non-empty when set.")
                object.__setattr__(self, field_name, value.strip())

        object.__setattr__(
            self, "market", _optional_enum(self.market, Market, "market")
        )
        object.__setattr__(
            self, "asset_class",
            _optional_enum(self.asset_class, AssetClass, "asset_class")
        )
        object.__setattr__(
            self, "instrument_type",
            _optional_enum(
                self.instrument_type, InstrumentType, "instrument_type"
            )
        )
        object.__setattr__(
            self, "option_type",
            _optional_enum(self.option_type, OptionType, "option_type")
        )

        object.__setattr__(
            self, "tick_size", _positive_decimal(self.tick_size, "tick_size")
        )
        object.__setattr__(
            self,
            "contract_multiplier",
            _positive_decimal(self.contract_multiplier, "contract_multiplier"),
        )

        if isinstance(self.lot_size, bool) or not isinstance(self.lot_size, int):
            raise ValueError("lot_size must be a positive integer.")
        if self.lot_size <= 0:
            raise ValueError("lot_size must be a positive integer.")

        if self.expiry is not None and not isinstance(self.expiry, date):
            raise ValueError("expiry must be a datetime.date value.")

        if self.strike is not None:
            object.__setattr__(
                self, "strike", _positive_decimal(self.strike, "strike")
            )

        if self.instrument_type in (InstrumentType.FUTURE, InstrumentType.OPTION):
            if self.expiry is None:
                raise ValueError("Derivative instruments require an expiry date.")
            if not self.underlying_symbol:
                raise ValueError(
                    "Derivative instruments require an underlying_symbol."
                )

        if self.instrument_type == InstrumentType.OPTION:
            if self.strike is None or self.option_type is None:
                raise ValueError(
                    "Options require both strike and option_type."
                )
        elif self.strike is not None or self.option_type is not None:
            raise ValueError(
                "strike and option_type are only valid for options."
            )

    @property
    def canonical_key(self) -> str:
        """Return a stable contract key independent of provider identifiers."""
        parts = [
            self.market.value,
            self.exchange.upper(),
            self.segment.upper(),
            self.symbol.upper(),
        ]
        if self.expiry is not None:
            parts.append(self.expiry.isoformat())
        if self.instrument_type == InstrumentType.OPTION:
            parts.extend([
                format(self.strike.normalize(), "f"),
                self.option_type.value,
            ])
        return ":".join(parts)
