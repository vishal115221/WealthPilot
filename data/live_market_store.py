"""Persistent SQLite storage for read-only live market ticks."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Iterable

DEFAULT_DB_PATH = Path("data/wealthpilot.db")
IST = ZoneInfo("Asia/Kolkata")


def _to_ist(value, *, assume_timezone=timezone.utc):
    """Return an ISO-8601 IST timestamp; retain None for missing values.

    UTC storage fields are interpreted as UTC. Exchange timestamps without
    timezone information are treated as IST because they originate at NSE.
    """
    if value is None:
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=assume_timezone)
    return parsed.astimezone(IST).isoformat()


def _connect(db_path=DEFAULT_DB_PATH):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=10000")
    return connection


def initialize_live_market_store(db_path=DEFAULT_DB_PATH):
    with _connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS live_market_ticks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                instrument_token INTEGER NOT NULL,
                exchange_timestamp TEXT,
                received_at_utc TEXT NOT NULL,
                last_price REAL,
                volume_traded INTEGER,
                last_traded_quantity INTEGER,
                average_traded_price REAL,
                oi INTEGER,
                raw_json TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_live_ticks_token_time
            ON live_market_ticks(instrument_token, exchange_timestamp)
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS live_market_stream_health (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                status TEXT NOT NULL,
                started_at_utc TEXT,
                last_tick_at_utc TEXT,
                last_error TEXT,
                ticks_received INTEGER NOT NULL DEFAULT 0,
                updated_at_utc TEXT NOT NULL
            )
        """)


def save_live_ticks(ticks: Iterable[dict], db_path=DEFAULT_DB_PATH) -> int:
    """Persist raw ticks without fabricating missing fields or volume."""
    prepared = []
    received_at = datetime.now(timezone.utc).isoformat()
    for tick in ticks:
        if not isinstance(tick, dict):
            raise ValueError("Each market tick must be a dictionary.")
        token = tick.get("instrument_token")
        if isinstance(token, bool) or not isinstance(token, int) or token <= 0:
            raise ValueError("Each market tick requires a positive instrument_token.")
        exchange_timestamp = tick.get("exchange_timestamp")
        prepared.append((
            token,
            exchange_timestamp.isoformat() if hasattr(exchange_timestamp, "isoformat")
            else str(exchange_timestamp) if exchange_timestamp is not None else None,
            received_at,
            _number(tick.get("last_price")),
            _integer(tick.get("volume_traded")),
            _integer(tick.get("last_traded_quantity")),
            _number(tick.get("average_traded_price")),
            _integer(tick.get("oi")),
            json.dumps(tick, default=str),
        ))
    if not prepared:
        return 0

    initialize_live_market_store(db_path)
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.executemany("""
            INSERT INTO live_market_ticks (
                instrument_token, exchange_timestamp, received_at_utc,
                last_price, volume_traded, last_traded_quantity,
                average_traded_price, oi, raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, prepared)
        connection.execute("""
            INSERT INTO live_market_stream_health (
                id, status, started_at_utc, last_tick_at_utc,
                last_error, ticks_received, updated_at_utc
            ) VALUES (1, 'RUNNING', ?, ?, NULL, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                status='RUNNING',
                last_tick_at_utc=excluded.last_tick_at_utc,
                last_error=NULL,
                ticks_received=live_market_stream_health.ticks_received
                    + excluded.ticks_received,
                updated_at_utc=excluded.updated_at_utc
        """, (received_at, received_at, len(prepared), received_at))
    return len(prepared)


def _number(value):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _integer(value):
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def update_stream_status(
    status, *, error=None, clear_error=False, db_path=DEFAULT_DB_PATH
):
    """Update stream state without erasing an earlier failure by accident.

    Pass clear_error=True after a successful connection/recovery to clear the
    previous error. A normal STOPPED/ DISCONNECTED transition preserves it.
    """
    now = datetime.now(timezone.utc).isoformat()
    initialize_live_market_store(db_path)
    with _connect(db_path) as connection:
        connection.execute("""
            INSERT INTO live_market_stream_health (
                id, status, started_at_utc, last_error,
                ticks_received, updated_at_utc
            ) VALUES (1, ?, ?, ?, 0, ?)
            ON CONFLICT(id) DO UPDATE SET
                status=excluded.status,
                last_error=CASE
                    WHEN excluded.last_error IS NOT NULL THEN excluded.last_error
                    WHEN ? THEN NULL
                    ELSE live_market_stream_health.last_error
                END,
                updated_at_utc=excluded.updated_at_utc
        """, (
            status, now, str(error) if error else None, now, int(clear_error)
        ))


def get_live_market_health(db_path=DEFAULT_DB_PATH):
    initialize_live_market_store(db_path)
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM live_market_stream_health WHERE id=1"
        ).fetchone()
    if not row:
        return None
    result = dict(row)
    result["started_at_ist"] = _to_ist(result.get("started_at_utc"))
    result["last_tick_at_ist"] = _to_ist(result.get("last_tick_at_utc"))
    result["updated_at_ist"] = _to_ist(result.get("updated_at_utc"))
    return result


def get_recent_live_ticks(*, limit=20, instrument_token=None, db_path=DEFAULT_DB_PATH):
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer.")
    initialize_live_market_store(db_path)
    query = "SELECT * FROM live_market_ticks"
    parameters = []
    if instrument_token is not None:
        query += " WHERE instrument_token=?"
        parameters.append(int(instrument_token))
    query += " ORDER BY id DESC LIMIT ?"
    parameters.append(limit)
    with _connect(db_path) as connection:
        rows = connection.execute(query, parameters).fetchall()
    results = [dict(row) for row in reversed(rows)]
    for result in results:
        # Broker exchange timestamps without tzinfo represent exchange-local IST.
        result["exchange_timestamp_ist"] = _to_ist(
            result.get("exchange_timestamp"), assume_timezone=IST
        )
        result["received_at_ist"] = _to_ist(result.get("received_at_utc"))
    return results
