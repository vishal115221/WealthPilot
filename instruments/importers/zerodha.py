"""Translate Zerodha's instrument master into WealthPilot instruments.

This adapter supports NSE cash equities and NFO index/stock futures and
options. It follows Kite's documented instrument_type and segment values.
Other exchanges and contract families are reported as skipped.
"""

import re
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


def _underlying_symbol(row, trading_symbol):
    """Use Kite's name when populated; otherwise parse its documented symbol form."""
    name = row.get("name")
    if name is not None and str(name).strip():
        return str(name).strip().upper()
    match = re.match(r"^(.+?)(?=\d{2}[A-Z]{3})", trading_symbol.upper())
    if not match:
        raise ValueError(
            "Cannot determine derivative underlying from Zerodha name or trading symbol."
        )
    return match.group(1)


class ZerodhaInstrumentImporter:
    """Import supported rows from a KiteConnect instrument-master response."""

    SOURCE = "ZERODHA_KITE"
    # Kite documents instrument_type as EQ/FUT/CE/PE and segment as
    # NSE/NFO-FUT/NFO-OPT. Index underlyings are explicitly enumerated so
    # stock contracts are not accidentally classified as indices.
    INDEX_UNDERLYINGS = frozenset({
        "NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY",
        "NIFTYNXT50",
    })

    @classmethod
    def parse_row(cls, row):
        if not isinstance(row, dict):
            raise ValueError("Each Zerodha instrument row must be a dictionary.")

        exchange = _required_text(row, "exchange").upper()
        source_type = _required_text(row, "instrument_type").upper()
        source_segment = _required_text(row, "segment").upper()
        symbol = _required_text(row, "tradingsymbol")
        token = _required_text(row, "instrument_token")
        tick_size = _positive_decimal(row, "tick_size")
        lot_size = _positive_integer(row, "lot_size")

        expiry = None
        strike = None
        option_type = None
        underlying = None

        if exchange == "NSE" and source_segment == "NSE" and source_type == "EQ":
            asset_class = AssetClass.EQUITY
            instrument_type = InstrumentType.SPOT
            segment = "CASH"
        elif exchange == "NFO" and source_segment == "NFO-FUT" and source_type == "FUT":
            instrument_type = InstrumentType.FUTURE
            expiry = _expiry_date(row.get("expiry"))
            underlying = _underlying_symbol(row, symbol)
            asset_class = (
                AssetClass.INDEX
                if underlying in cls.INDEX_UNDERLYINGS
                else AssetClass.EQUITY
            )
            segment = "INDEX_FUTURES" if asset_class == AssetClass.INDEX else "STOCK_FUTURES"
        elif exchange == "NFO" and source_segment == "NFO-OPT" and source_type in {"CE", "PE"}:
            instrument_type = InstrumentType.OPTION
            expiry = _expiry_date(row.get("expiry"))
            underlying = _underlying_symbol(row, symbol)
            asset_class = (
                AssetClass.INDEX
                if underlying in cls.INDEX_UNDERLYINGS
                else AssetClass.EQUITY
            )
            segment = "INDEX_OPTIONS" if asset_class == AssetClass.INDEX else "STOCK_OPTIONS"
            strike = _positive_decimal(row, "strike")
            option_type = OptionType.CALL if source_type == "CE" else OptionType.PUT
        else:
            raise UnsupportedInstrumentRow(
                "Unsupported Zerodha instrument: "
                f"{exchange}/{source_segment}/{source_type}."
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
