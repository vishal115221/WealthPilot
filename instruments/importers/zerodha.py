"""Translate Zerodha's instrument master into WealthPilot instruments.

This first adapter intentionally supports NSE cash equities and NFO index/
stock futures and options. Other exchanges and contract families are reported
as skipped until their specifications and session rules are validated.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from instruments.models import (
    AssetClass,
    Instrument,
    InstrumentType,
    Market,
    OptionType,
)


class UnsupportedInstrumentRow(ValueError):
    """Raised when a valid source row belongs to an unsupported contract type."""


@dataclass(frozen=True)
class InstrumentImportReport:
    source: str
    received_count: int
    imported_count: int
    skipped_count: int
    skipped_reasons: dict[str, int]


def _required_text(row, field):
    value = row.get(field)
    if value is None or not str(value).strip():
        raise ValueError(f"Zerodha instrument row is missing {field!r}.")
    return str(value).strip()


def _positive_decimal(row, field):
    try:
        value = Decimal(str(row.get(field)))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(
            f"Zerodha instrument field {field!r} must be numeric."
        ) from exc
    if not value.is_finite() or value <= 0:
        raise ValueError(
            f"Zerodha instrument field {field!r} must be positive."
        )
    return value


def _positive_integer(row, field):
    value = row.get(field)
    if isinstance(value, bool):
        raise ValueError(f"Zerodha instrument field {field!r} must be a positive integer.")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Zerodha instrument field {field!r} must be a positive integer."
        ) from exc
    if str(value).strip() not in {str(number), f"{number}.0"} or number <= 0:
        raise ValueError(
            f"Zerodha instrument field {field!r} must be a positive integer."
        )
    return number


def _expiry_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise ValueError("Zerodha derivative expiry must be an ISO date.") from exc
    raise ValueError("Zerodha derivative row is missing a valid expiry.")


class ZerodhaInstrumentImporter:
    """Import supported rows from a KiteConnect instrument-master response."""

    SOURCE = "ZERODHA_KITE"
    SUPPORTED_TYPES = {
        ("NSE", "EQ"): (AssetClass.EQUITY, InstrumentType.SPOT, "CASH"),
        ("NFO", "FUTIDX"): (
            AssetClass.INDEX, InstrumentType.FUTURE, "INDEX_FUTURES"
        ),
        ("NFO", "FUTSTK"): (
            AssetClass.EQUITY, InstrumentType.FUTURE, "STOCK_FUTURES"
        ),
        ("NFO", "OPTIDX"): (
            AssetClass.INDEX, InstrumentType.OPTION, "INDEX_OPTIONS"
        ),
        ("NFO", "OPTSTK"): (
            AssetClass.EQUITY, InstrumentType.OPTION, "STOCK_OPTIONS"
        ),
    }

    @classmethod
    def parse_row(cls, row):
        if not isinstance(row, dict):
            raise ValueError("Each Zerodha instrument row must be a dictionary.")

        exchange = _required_text(row, "exchange").upper()
        source_type = _required_text(row, "instrument_type").upper()
        mapping = cls.SUPPORTED_TYPES.get((exchange, source_type))
        if mapping is None:
            raise UnsupportedInstrumentRow(
                f"Unsupported Zerodha instrument type: {exchange}/{source_type}."
            )

        asset_class, instrument_type, segment = mapping
        symbol = _required_text(row, "tradingsymbol")
        token = _required_text(row, "instrument_token")
        tick_size = _positive_decimal(row, "tick_size")
        lot_size = _positive_integer(row, "lot_size")

        expiry = None
        strike = None
        option_type = None
        underlying = None

        if instrument_type in (InstrumentType.FUTURE, InstrumentType.OPTION):
            expiry = _expiry_date(row.get("expiry"))
            underlying = _required_text(row, "name")

        if instrument_type == InstrumentType.OPTION:
            strike = _positive_decimal(row, "strike")
            if source_type.endswith("CE"):
                option_type = OptionType.CALL
            elif source_type.endswith("PE"):
                option_type = OptionType.PUT
            else:
                # Kite instrument_type is OPTIDX/OPTSTK; option right is
                # encoded in the trading symbol suffix, not instrument_type.
                if symbol.upper().endswith("CE"):
                    option_type = OptionType.CALL
                elif symbol.upper().endswith("PE"):
                    option_type = OptionType.PUT
                else:
                    raise ValueError(
                        "Cannot determine option right from Zerodha trading symbol."
                    )

        instrument = Instrument(
            instrument_id="WP:" + ":".join([
                "INDIA", exchange, segment, symbol.upper(),
                expiry.isoformat() if expiry else "SPOT",
                str(strike) if strike is not None else "",
                option_type.value if option_type else "",
            ]).rstrip(":"),
            symbol=symbol,
            market=Market.INDIA,
            exchange=exchange,
            segment=segment,
            asset_class=asset_class,
            instrument_type=instrument_type,
            currency="INR",
            timezone="Asia/Kolkata",
            tick_size=tick_size,
            lot_size=lot_size,
            expiry=expiry,
            strike=strike,
            option_type=option_type,
            underlying_symbol=underlying,
            provider_symbol=symbol,
            provider_token=token,
        )
        return instrument

    @classmethod
    def import_rows(cls, rows, store):
        """Validate all supported rows, then persist them in one atomic batch.

        Unsupported exchange/product rows are counted and skipped. A malformed
        supported row aborts the import before any records are written.
        """
        if rows is None:
            raise ValueError("Zerodha returned no instrument-master response.")

        instruments = []
        skipped = Counter()
        received = 0

        for row in rows:
            received += 1
            try:
                instruments.append(cls.parse_row(row))
            except UnsupportedInstrumentRow as exc:
                skipped[str(exc)] += 1

        store.save_many(instruments)
        return InstrumentImportReport(
            source=cls.SOURCE,
            received_count=received,
            imported_count=len(instruments),
            skipped_count=sum(skipped.values()),
            skipped_reasons=dict(sorted(skipped.items())),
        )

    @classmethod
    def fetch_and_import(cls, kite_client, store, exchange=None):
        """Fetch the official instrument dump through an authenticated Kite client."""
        if not hasattr(kite_client, "instruments"):
            raise TypeError("kite_client must provide an instruments() method.")

        rows = (
            kite_client.instruments()
            if exchange is None
            else kite_client.instruments(exchange)
        )
        return cls.import_rows(rows, store)
