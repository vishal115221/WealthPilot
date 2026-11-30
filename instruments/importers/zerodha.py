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


class NonTradableInstrumentRow(UnsupportedInstrumentRow):
    """Raised for exchange reference rows that are not tradable contracts."""


@dataclass(frozen=True)
class InstrumentImportReport:
    source: str
    received_count: int
    imported_count: int
    skipped_count: int
    skipped_reasons: dict[str, int]
    inserted_count: int = 0
    updated_count: int = 0
    unchanged_count: int = 0
    deactivated_count: int = 0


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
    """Use Kite's name when populated; otherwise parse its trading symbol."""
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
    INDEX_UNDERLYINGS = frozenset({
        "NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50",
    })
    # Store scopes use WealthPilot's normalized segment names. Source segments
    # are kept separately for validating the rows in Zerodha's dump.
    REFRESH_SCOPES = {
        "NSE": ("CASH",),
        "NFO": (
            "INDEX_FUTURES", "STOCK_FUTURES",
            "INDEX_OPTIONS", "STOCK_OPTIONS",
        ),
    }
    SOURCE_REFRESH_SEGMENTS = {
        "NSE": ("NSE",),
        "NFO": ("NFO-FUT", "NFO-OPT"),
    }

    @classmethod
    def parse_row(cls, row):
        if not isinstance(row, dict):
            raise ValueError("Each Zerodha instrument row must be a dictionary.")

        exchange = _required_text(row, "exchange").upper()
        source_type = _required_text(row, "instrument_type").upper()
        source_segment = _required_text(row, "segment").upper()
        symbol = _required_text(row, "tradingsymbol")
        token = _required_text(row, "instrument_token")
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
                AssetClass.INDEX if underlying in cls.INDEX_UNDERLYINGS
                else AssetClass.EQUITY
            )
            segment = (
                "INDEX_FUTURES" if asset_class == AssetClass.INDEX
                else "STOCK_FUTURES"
            )
        elif exchange == "NFO" and source_segment == "NFO-OPT" and source_type in {"CE", "PE"}:
            instrument_type = InstrumentType.OPTION
            expiry = _expiry_date(row.get("expiry"))
            underlying = _underlying_symbol(row, symbol)
            asset_class = (
                AssetClass.INDEX if underlying in cls.INDEX_UNDERLYINGS
                else AssetClass.EQUITY
            )
            segment = (
                "INDEX_OPTIONS" if asset_class == AssetClass.INDEX
                else "STOCK_OPTIONS"
            )
            strike = _positive_decimal(row, "strike")
            option_type = OptionType.CALL if source_type == "CE" else OptionType.PUT
        else:
            raise UnsupportedInstrumentRow(
                "Unsupported Zerodha instrument: "
                f"{exchange}/{source_segment}/{source_type}."
            )

        # NSE's instrument dump can also contain index/reference rows (for
        # example, "NIFTY 50") that are not tradable cash-equity contracts.
        # These may carry a zero tick size. Exclude these reference rows rather
        # than weakening the positive tick-size invariant for tradable assets.
        raw_tick_size = row.get("tick_size")
        if (
            exchange == "NSE"
            and source_segment == "NSE"
            and source_type == "EQ"
            and any(char.isspace() for char in symbol.strip())
            and (raw_tick_size is None or Decimal(str(raw_tick_size)) <= 0)
        ):
            raise NonTradableInstrumentRow(
                f"Non-tradable NSE index/reference row {symbol!r}."
            )

        tick_size = _positive_decimal(row, "tick_size")
        lot_size = _positive_integer(row, "lot_size")

        return Instrument(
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
            company_name=(
                str(row.get("name") or "").strip() or None
            ) if segment == "CASH" else None,
        )

    @classmethod
    def import_rows(cls, rows, store):
        """Validate all supported rows, then persist them in one atomic batch."""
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
    def refresh_rows(cls, rows, store, *, exchange):
        """Reconcile a complete exchange snapshot without risking partial deactivation.

        Only NSE cash or NFO futures/options scopes are currently supported.
        Any unsupported row inside the requested scope aborts the refresh,
        because treating an unknown row as absent could deactivate valid data.
        """
        if rows is None:
            raise ValueError("Zerodha returned no instrument-master response.")
        exchange_value = str(exchange).strip().upper()
        if exchange_value not in cls.REFRESH_SCOPES:
            raise ValueError(f"Refresh is not supported for exchange {exchange_value!r}.")

        segments = cls.REFRESH_SCOPES[exchange_value]
        source_segments = cls.SOURCE_REFRESH_SEGMENTS[exchange_value]
        instruments = []
        skipped = Counter()
        received = 0
        for row in rows:
            received += 1
            if not isinstance(row, dict):
                raise ValueError("Each Zerodha instrument row must be a dictionary.")
            row_exchange = str(row.get("exchange", "")).strip().upper()
            row_segment = str(row.get("segment", "")).strip().upper()
            try:
                instruments.append(cls.parse_row(row))
            except NonTradableInstrumentRow as exc:
                skipped[str(exc)] += 1
            except UnsupportedInstrumentRow as exc:
                if row_exchange == exchange_value and row_segment in source_segments:
                    raise ValueError(
                        "Cannot safely refresh snapshot: unsupported row exists "
                        f"inside requested scope ({exc})."
                    ) from exc
                skipped[str(exc)] += 1

        if not instruments:
            raise ValueError("Refusing to refresh from a snapshot with no supported instruments.")

        counts = store.reconcile_snapshot(
            instruments,
            market=Market.INDIA,
            exchange=exchange_value,
            segments=segments,
            source=cls.SOURCE,
            received_count=received,
            skipped_count=sum(skipped.values()),
        )
        return InstrumentImportReport(
            source=cls.SOURCE,
            received_count=received,
            imported_count=len(instruments),
            skipped_count=sum(skipped.values()),
            skipped_reasons=dict(sorted(skipped.items())),
            **counts,
        )

    @classmethod
    def fetch_and_import(cls, kite_client, store, exchange=None):
        """Fetch and insert a one-time catalogue using an authenticated Kite client."""
        if not hasattr(kite_client, "instruments"):
            raise TypeError("kite_client must provide an instruments() method.")
        rows = (
            kite_client.instruments()
            if exchange is None
            else kite_client.instruments(exchange)
        )
        return cls.import_rows(rows, store)

    @classmethod
    def fetch_and_refresh(cls, kite_client, store, *, exchange):
        """Fetch a complete exchange dump and reconcile its supported scope."""
        if not hasattr(kite_client, "instruments"):
            raise TypeError("kite_client must provide an instruments() method.")
        exchange_value = str(exchange).strip().upper()
        if exchange_value not in cls.REFRESH_SCOPES:
            raise ValueError(f"Refresh is not supported for exchange {exchange_value!r}.")
        return cls.refresh_rows(
            kite_client.instruments(exchange_value),
            store,
            exchange=exchange_value,
        )
