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
        instrument.company_name,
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
        company_name=row["company_name"],
    )


class InstrumentStore:
    """Store instrument definitions durably without enabling trading.

    Duplicate identities are rejected by insert operations. Snapshot
    reconciliation is explicit, scoped and atomic: it upserts contracts in
    the selected scope and deactivates only contracts absent from that scope.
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
                    company_name TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(instruments)")}
            if "company_name" not in columns:
                connection.execute("ALTER TABLE instruments ADD COLUMN company_name TEXT")
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_instruments_market_segment
                ON instruments (market, exchange, segment, active)
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_instruments_symbol
                ON instruments (symbol, exchange)
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS instrument_refresh_runs (
                    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    market TEXT NOT NULL,
                    exchange TEXT NOT NULL,
                    segments TEXT NOT NULL,
                    received_count INTEGER NOT NULL,
                    imported_count INTEGER NOT NULL,
                    inserted_count INTEGER NOT NULL,
                    updated_count INTEGER NOT NULL,
                    unchanged_count INTEGER NOT NULL,
                    deactivated_count INTEGER NOT NULL,
                    skipped_count INTEGER NOT NULL,
                    completed_at TEXT NOT NULL
                )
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
        placeholders = ",".join(["?"] * 21)

        with _connect(self.db_path) as connection:
            connection.executemany(
                f"""
                INSERT INTO instruments (
                    instrument_id, symbol, market, exchange, segment,
                    asset_class, instrument_type, currency, timezone,
                    tick_size, lot_size, contract_multiplier, expiry, strike,
                    option_type, underlying_symbol, provider_symbol,
                    provider_token, active, canonical_key, company_name,
                    created_at, updated_at
                )
                VALUES ({placeholders}, ?, ?)
                """,
                [(*_to_record(item), now, now) for item in batch],
            )

    def reconcile_snapshot(
        self,
        instruments,
        *,
        market,
        exchange,
        segments,
        source,
        received_count,
        skipped_count=0,
    ):
        """Atomically reconcile a complete, non-empty instrument snapshot.

        Existing rows are matched by canonical contract key. Their internal
        instrument_id and created_at are preserved while provider metadata and
        contract specifications are refreshed. Missing rows are deactivated
        only inside the explicitly supplied market/exchange/segment scope.
        """
        batch = list(instruments)
        if not batch:
            raise ValueError("Refusing to reconcile an empty instrument snapshot.")
        if any(not isinstance(item, Instrument) for item in batch):
            raise TypeError("Only validated Instrument objects can be reconciled.")

        market_value = market.value if hasattr(market, "value") else str(market).upper()
        exchange_value = str(exchange).strip().upper()
        segment_values = tuple(sorted({
            str(item.value if hasattr(item, "value") else item).strip().upper()
            for item in segments
        }))
        if not market_value or not exchange_value or not segment_values:
            raise ValueError("Snapshot market, exchange and segments are required.")
        if not source or not str(source).strip():
            raise ValueError("Snapshot source is required.")
        if isinstance(received_count, bool) or received_count < len(batch):
            raise ValueError("received_count cannot be less than imported instruments.")
        if isinstance(skipped_count, bool) or skipped_count < 0:
            raise ValueError("skipped_count cannot be negative.")

        ids = [item.instrument_id for item in batch]
        keys = [item.canonical_key for item in batch]
        if len(ids) != len(set(ids)):
            raise ValueError("Snapshot contains duplicate instrument_id values.")
        if len(keys) != len(set(keys)):
            raise ValueError("Snapshot contains duplicate instrument contracts.")
        for item in batch:
            if (
                item.market.value != market_value
                or item.exchange.upper() != exchange_value
                or item.segment.upper() not in segment_values
            ):
                raise ValueError(
                    "Snapshot contains an instrument outside its declared scope."
                )

        now = datetime.now(timezone.utc).isoformat()
        inserted = updated = unchanged = deactivated = 0
        segment_placeholders = ",".join("?" for _ in segment_values)

        with _connect(self.db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                CREATE TEMP TABLE incoming_instrument_keys (
                    canonical_key TEXT PRIMARY KEY
                )
            """)
            connection.executemany(
                "INSERT INTO incoming_instrument_keys (canonical_key) VALUES (?)",
                [(key,) for key in keys],
            )

            for instrument in batch:
                record = _to_record(instrument)
                existing = connection.execute(
                    "SELECT * FROM instruments WHERE canonical_key=?",
                    (instrument.canonical_key,),
                ).fetchone()

                if existing is None:
                    placeholders = ",".join(["?"] * 23)
                    connection.execute(
                        f"""
                        INSERT INTO instruments (
                            instrument_id, symbol, market, exchange, segment,
                            asset_class, instrument_type, currency, timezone,
                            tick_size, lot_size, contract_multiplier, expiry, strike,
                            option_type, underlying_symbol, provider_symbol,
                            provider_token, active, canonical_key, company_name,
                            created_at, updated_at
                        ) VALUES ({placeholders})
                        """,
                        (*record, now, now),
                    )
                    inserted += 1
                    continue

                old_record = _to_record(_from_row(existing))
                if old_record[1:] == record[1:]:
                    unchanged += 1
                    continue

                assignments = """
                    symbol=?, market=?, exchange=?, segment=?, asset_class=?,
                    instrument_type=?, currency=?, timezone=?, tick_size=?,
                    lot_size=?, contract_multiplier=?, expiry=?, strike=?,
                    option_type=?, underlying_symbol=?, provider_symbol=?,
                    provider_token=?, active=?, canonical_key=?, company_name=?, updated_at=?
                """
                connection.execute(
                    f"UPDATE instruments SET {assignments} WHERE instrument_id=?",
                    (*record[1:], now, existing["instrument_id"]),
                )
                updated += 1

            scope_values = [market_value, exchange_value, *segment_values]
            cursor = connection.execute(
                f"""
                UPDATE instruments
                SET active=0, updated_at=?
                WHERE market=? AND exchange=?
                  AND segment IN ({segment_placeholders})
                  AND active=1
                  AND canonical_key NOT IN (
                      SELECT canonical_key FROM incoming_instrument_keys
                  )
                """,
                [now, *scope_values],
            )
            deactivated = cursor.rowcount

            connection.execute(
                """
                INSERT INTO instrument_refresh_runs (
                    source, market, exchange, segments, received_count,
                    imported_count, inserted_count, updated_count,
                    unchanged_count, deactivated_count, skipped_count,
                    completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(source).strip(), market_value, exchange_value,
                    ",".join(segment_values), received_count, len(batch),
                    inserted, updated, unchanged, deactivated, skipped_count, now,
                ),
            )

        return {
            "inserted_count": inserted,
            "updated_count": updated,
            "unchanged_count": unchanged,
            "deactivated_count": deactivated,
        }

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
            provider_token=?, active=?, canonical_key=?, company_name=?, updated_at=?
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
        search=None,
        limit=None,
        offset=0,
    ):
        """List instruments with optional SQL-side search and pagination."""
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
        if search and str(search).strip():
            clauses.append("(UPPER(symbol) LIKE ? OR UPPER(COALESCE(underlying_symbol, '')) LIKE ? OR UPPER(COALESCE(company_name, '')) LIKE ?)")
            pattern = f"%{str(search).strip().upper()}%"
            values.extend([pattern, pattern, pattern])

        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer.")
        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0
        ):
            raise ValueError("limit must be a positive integer when provided.")

        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        query = "SELECT * FROM instruments" + where + " ORDER BY canonical_key"
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            values.extend([limit, offset])
        elif offset:
            query += " LIMIT -1 OFFSET ?"
            values.append(offset)

        with _connect(self.db_path) as connection:
            rows = connection.execute(query, values).fetchall()
        return tuple(_from_row(row) for row in rows)

    def count_instruments(
        self,
        *,
        market=None,
        exchange=None,
        segment=None,
        asset_class=None,
        instrument_type=None,
        active_only=False,
        search=None,
    ):
        """Count matching instruments without loading their records."""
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
        if search and str(search).strip():
            clauses.append("(UPPER(symbol) LIKE ? OR UPPER(COALESCE(underlying_symbol, '')) LIKE ? OR UPPER(COALESCE(company_name, '')) LIKE ?)")
            pattern = f"%{str(search).strip().upper()}%"
            values.extend([pattern, pattern, pattern])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with _connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM instruments" + where, values
            ).fetchone()
        return int(row["count"])

    def list_refresh_runs(self, *, limit=20):
        """Return recent catalogue refresh audit records, newest first."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer.")
        with _connect(self.db_path) as connection:
            rows = connection.execute(
                "SELECT * FROM instrument_refresh_runs "
                "ORDER BY run_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return tuple(dict(row) for row in rows)

    def __len__(self):
        with _connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM instruments"
            ).fetchone()
        return row["count"]
