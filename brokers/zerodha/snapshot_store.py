"""SQLite storage for timestamped Zerodha account snapshots and worker health."""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB_PATH = Path("data/wealthpilot.db")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def get_connection(db_path=DEFAULT_DB_PATH):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=10000")
    return connection


def initialize_database(db_path=DEFAULT_DB_PATH):
    with get_connection(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS account_snapshots (
                dataset TEXT PRIMARY KEY,
                payload_json TEXT,
                fetched_at TEXT,
                last_good_at TEXT,
                status TEXT NOT NULL,
                error_message TEXT,
                consecutive_failures INTEGER NOT NULL DEFAULT 0
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS live_orders (
                broker_id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS live_trades (
                broker_id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS worker_health (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                status TEXT NOT NULL,
                started_at TEXT,
                last_cycle_at TEXT,
                last_success_at TEXT,
                last_error TEXT,
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
        """)


def save_success(dataset, payload, db_path=DEFAULT_DB_PATH):
    now = utc_now()
    serialized = json.dumps(payload, default=str)
    with get_connection(db_path) as connection:
        connection.execute("""
            INSERT INTO account_snapshots (
                dataset, payload_json, fetched_at, last_good_at,
                status, error_message, consecutive_failures
            )
            VALUES (?, ?, ?, ?, 'OK', NULL, 0)
            ON CONFLICT(dataset) DO UPDATE SET
                payload_json = excluded.payload_json,
                fetched_at = excluded.fetched_at,
                last_good_at = excluded.last_good_at,
                status = 'OK',
                error_message = NULL,
                consecutive_failures = 0
        """, (dataset, serialized, now, now))


def save_failure(dataset, error, db_path=DEFAULT_DB_PATH):
    with get_connection(db_path) as connection:
        connection.execute("""
            INSERT INTO account_snapshots (
                dataset, status, error_message, consecutive_failures
            )
            VALUES (?, 'ERROR', ?, 1)
            ON CONFLICT(dataset) DO UPDATE SET
                status = 'ERROR',
                error_message = excluded.error_message,
                consecutive_failures =
                    account_snapshots.consecutive_failures + 1
        """, (dataset, str(error)))


def _decode_snapshot(row):
    result = dict(row)
    result["payload"] = (
        json.loads(result["payload_json"])
        if result["payload_json"] is not None else None
    )
    return result


def get_snapshot(dataset, db_path=DEFAULT_DB_PATH):
    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM account_snapshots WHERE dataset = ?", (dataset,)
        ).fetchone()
    return _decode_snapshot(row) if row else None


def get_all_snapshots(db_path=DEFAULT_DB_PATH):
    with get_connection(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM account_snapshots ORDER BY dataset"
        ).fetchall()
    return {row["dataset"]: _decode_snapshot(row) for row in rows}


def start_worker_health(db_path=DEFAULT_DB_PATH):
    """Start a new worker run and reset run-specific health fields."""
    now = utc_now()
    with get_connection(db_path) as connection:
        connection.execute("""
            INSERT INTO worker_health (
                id, status, started_at, last_cycle_at, last_success_at,
                last_error, consecutive_failures, updated_at
            )
            VALUES (1, 'RUNNING', ?, NULL, NULL, NULL, 0, ?)
            ON CONFLICT(id) DO UPDATE SET
                status = 'RUNNING',
                started_at = excluded.started_at,
                last_cycle_at = NULL,
                last_success_at = NULL,
                last_error = NULL,
                consecutive_failures = 0,
                updated_at = excluded.updated_at
        """, (now, now))


def update_worker_health(
    status,
    last_cycle_at=None,
    last_success_at=None,
    last_error=None,
    db_path=DEFAULT_DB_PATH,
):
    """Update worker health without resetting the current run's start time."""
    now = utc_now()
    with get_connection(db_path) as connection:
        connection.execute("""
            INSERT INTO worker_health (
                id, status, started_at, last_cycle_at, last_success_at,
                last_error, consecutive_failures, updated_at
            )
            VALUES (
                1, ?, ?, ?, ?, ?,
                CASE WHEN ? IS NULL THEN 0 ELSE 1 END, ?
            )
            ON CONFLICT(id) DO UPDATE SET
                status = excluded.status,
                started_at = COALESCE(
                    worker_health.started_at, excluded.started_at
                ),
                last_cycle_at = COALESCE(
                    excluded.last_cycle_at, worker_health.last_cycle_at
                ),
                last_success_at = COALESCE(
                    excluded.last_success_at, worker_health.last_success_at
                ),
                last_error = CASE
                    WHEN excluded.status = 'STOPPED'
                        THEN worker_health.last_error
                    ELSE excluded.last_error
                END,
                consecutive_failures = CASE
                    WHEN excluded.status = 'STOPPED'
                        THEN worker_health.consecutive_failures
                    WHEN excluded.last_error IS NOT NULL
                        THEN worker_health.consecutive_failures + 1
                    WHEN excluded.status = 'RUNNING'
                        THEN 0
                    ELSE worker_health.consecutive_failures
                END,
                updated_at = excluded.updated_at
        """, (
            status, now if status == "RUNNING" else None,
            last_cycle_at, last_success_at, last_error, last_error, now,
        ))


def get_worker_health(db_path=DEFAULT_DB_PATH):
    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM worker_health WHERE id = 1"
        ).fetchone()
    return dict(row) if row else None



def _archive_broker_records(
    table,
    records,
    id_field,
    db_path=DEFAULT_DB_PATH,
):
    """Upsert broker records by stable broker ID, retaining first-seen time."""
    if table not in {"live_orders", "live_trades"}:
        raise ValueError("Unsupported broker history table.")
    if not isinstance(records, list):
        raise ValueError(f"{table} payload must be a list.")

    prepared = []
    now = utc_now()
    for record in records:
        if not isinstance(record, dict):
            raise ValueError(f"Each {table} record must be an object.")
        broker_id = record.get(id_field)
        if broker_id is None or not str(broker_id).strip():
            raise ValueError(f"Each {table} record requires {id_field}.")
        prepared.append((
            str(broker_id).strip(),
            json.dumps(record, default=str),
            now,
        ))

    with get_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.executemany(
            f"""
            INSERT INTO {table} (
                broker_id, payload_json, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(broker_id) DO UPDATE SET
                payload_json=excluded.payload_json,
                last_seen_at=excluded.last_seen_at
            """,
            [(broker_id, payload, now, now) for broker_id, payload, _ in prepared],
        )

    return len(prepared)


def archive_live_orders(records, db_path=DEFAULT_DB_PATH):
    return _archive_broker_records(
        "live_orders", records, "order_id", db_path
    )


def archive_live_trades(records, db_path=DEFAULT_DB_PATH):
    return _archive_broker_records(
        "live_trades", records, "trade_id", db_path
    )


def _get_archived_records(table, db_path=DEFAULT_DB_PATH):
    if table not in {"live_orders", "live_trades"}:
        raise ValueError("Unsupported broker history table.")
    # Older local databases may predate retained live-history tables.
    # Create missing tables idempotently before attempting a history read.
    initialize_database(db_path)
    with get_connection(db_path) as connection:
        rows = connection.execute(
            f"SELECT payload_json FROM {table} ORDER BY first_seen_at DESC, broker_id DESC"
        ).fetchall()
    return [json.loads(row["payload_json"]) for row in rows]


def get_archived_live_orders(db_path=DEFAULT_DB_PATH):
    return _get_archived_records("live_orders", db_path)


def get_archived_live_trades(db_path=DEFAULT_DB_PATH):
    return _get_archived_records("live_trades", db_path)
