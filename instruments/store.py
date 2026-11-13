"""Persistent SQLite storage for validated WealthPilot instruments."""

import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from instruments.models import (
    AssetClass,
    Instrument,
    InstrumentType,
    Market,
    OptionType,
)


DEFAULT_DB_PATH = Path("data/instruments.db")


def _connect(db_path=DEFAULT_DB_PATH):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=10000")
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


def _to_record(instrument):
    return (
        instrument.instrument_id,
        instrument.symbol,
        instrument.market.value,
        instrument.exchange,
        instrument.segment,
        instrument.asset_class.value,
        instrument.instrument_type.value,
        instrument.currency,
        instrument.timezone,
        str(instrument.tick_size),
        instrument.lot_size,
        str(instrument.contract_multiplier),
        instrument.expiry.isoformat() if instrument.expiry else None,
        str(instrument.strike) if instrument.strike is not None else None,
        instrument.option_type.value if instrument.option_type else None,
        instrument.underlying_symbol,
        instrument.provider_symbol,
        instrument.provider_token,
        int(instrument.active),
        instrument.canonical_key,
    )


def _from_row(row):
    return Instrument(
        instrument_id=row["instrument_id"],
        symbol=row["symbol"],
        market=Market(row["market"]),
        exchange=row["exchange"],
        segment=row["segment"],
        asset_class=AssetClass(row["asset_class"]),
        instrument_type=InstrumentType(row["instrument_type"]),
        currency=row["currency"],
        timezone=row["timezone"],
        tick_size=Decimal(row["tick_size"]),
        lot_size=row["lot_size"],
        contract_multiplier=Decimal(row["contract_multiplier"]),
        expiry=date.fromisoformat(row["expiry"]) if row["expiry"] else None,
        strike=Decimal(row["strike"]) if row["strike"] is not None else None,
        option_type=OptionType(row["option_type"]) if row["option_type"] else None,
        underlying_symbol=row["underlying_symbol"],
        provider_symbol=row["provider_symbol"],
        provider_token=row["provider_token"],
        active=bool(row["active"]),
    )


class InstrumentStore:
    """Store instrument definitions durably without enabling trading.

    Duplicate identities are rejected. Updates are explicit through
    `update_instrument`; bulk imports can use `save_many`, which is atomic.
    """

    def __init__(self, db_path=DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.initialize()

    def initialize(self):
        with _connect(self.db_path) as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS instruments (
                    instrument_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    market TEXT NOT NULL,
                    exchange TEXT NOT NULL,
                    segment TEXT NOT NULL,
                    asset_class TEXT NOT NULL,
                    instrument_type TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    timezone TEXT NOT NULL,
                    tick_size TEXT NOT NULL,
                    lot_size INTEGER NOT NULL CHECK (lot_size > 0),
                    contract_multiplier TEXT NOT NULL,
                    expiry TEXT,
                    strike TEXT,
                    option_type TEXT,
                    underlying_symbol TEXT,
                    provider_symbol TEXT,
                    provider_token TEXT,
                    active INTEGER NOT NULL CHECK (active IN (0, 1)),
                    canonical_key TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_instruments_market_segment
                ON instruments (market, exchange, segment, active)
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_instruments_symbol
                ON instruments (symbol, exchange)
            """)

    def save(self, instrument: Instrument) -> Instrument:
        self.save_many([instrument])
        return instrument

    def save_many(self, instruments):
        """Insert a batch atomically; any duplicate rolls back the whole batch."""
        batch = list(instruments)
        if any(not isinstance(item, Instrument) for item in batch):
            raise TypeError("Only validated Instrument objects can be stored.")

        ids = [item.instrument_id for item in batch]
        keys = [item.canonical_key for item in batch]
        if len(ids) != len(set(ids)):
            raise ValueError("Batch contains duplicate instrument_id values.")
        if len(keys) != len(set(keys)):
            raise ValueError("Batch contains duplicate instrument contracts.")

        now = datetime.now(timezone.utc).isoformat()
        placeholders = ",".join(["?"] * 20)

        with _connect(self.db_path) as connection:
            connection.executemany(
                f"""
                INSERT INTO instruments (
                    instrument_id, symbol, market, exchange, segment,
                    asset_class, instrument_type, currency, timezone,
                    tick_size, lot_size, contract_multiplier, expiry, strike,
                    option_type, underlying_symbol, provider_symbol,
                    provider_token, active, canonical_key,
                    created_at, updated_at
                )
                VALUES ({placeholders}, ?, ?)
                """,
                [(*_to_record(item), now, now) for item in batch],
            )

    def update_instrument(self, instrument: Instrument) -> Instrument:
        """Update an existing internal ID while protecting contract uniqueness."""
        if not isinstance(instrument, Instrument):
            raise TypeError("Only validated Instrument objects can be stored.")

        record = _to_record(instrument)
        now = datetime.now(timezone.utc).isoformat()
        assignments = """
            symbol=?, market=?, exchange=?, segment=?, asset_class=?,
            instrument_type=?, currency=?, timezone=?, tick_size=?,
            lot_size=?, contract_multiplier=?, expiry=?, strike=?,
            option_type=?, underlying_symbol=?, provider_symbol=?,
            provider_token=?, active=?, canonical_key=?, updated_at=?
        """

        with _connect(self.db_path) as connection:
            cursor = connection.execute(
                f"UPDATE instruments SET {assignments} WHERE instrument_id=?",
                (*record[1:], now, record[0]),
            )
            if cursor.rowcount != 1:
                raise KeyError(
                    f"Unknown instrument_id: {instrument.instrument_id}."
                )

        return instrument

    def get(self, instrument_id: str) -> Instrument:
        with _connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT * FROM instruments WHERE instrument_id=?",
                (instrument_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown instrument_id: {instrument_id}.")
        return _from_row(row)

    def find(self, canonical_key: str) -> Instrument:
        with _connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT * FROM instruments WHERE canonical_key=?",
                (canonical_key,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown instrument contract: {canonical_key}.")
        return _from_row(row)

    def list_instruments(
        self,
        *,
        market=None,
        exchange=None,
        segment=None,
        asset_class=None,
        instrument_type=None,
        active_only=False,
    ):
        filters = {
            "market": market,
            "exchange": exchange,
            "segment": segment,
            "asset_class": asset_class,
            "instrument_type": instrument_type,
        }
        clauses = []
        values = []
        for field, value in filters.items():
            if value is not None:
                normalized = (
                    value.value if hasattr(value, "value")
                    else str(value).strip().upper()
                )
                clauses.append(f"{field}=?")
                values.append(normalized)

        if active_only:
            clauses.append("active=1")

        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with _connect(self.db_path) as connection:
            rows = connection.execute(
                "SELECT * FROM instruments" + where
                + " ORDER BY canonical_key",
                values,
            ).fetchall()

        return tuple(_from_row(row) for row in rows)

    def __len__(self):
        with _connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM instruments"
            ).fetchone()
        return row["count"]
