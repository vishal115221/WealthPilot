
"""SQLite storage for timestamped Zerodha account snapshots."""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_DB_PATH = Path("data/wealthpilot.db")


def get_connection(db_path=DEFAULT_DB_PATH):
    """Create a SQLite connection with safe concurrent access settings."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=10000")
    return connection


def initialize_database(db_path=DEFAULT_DB_PATH):
    """Create the snapshot table if it does not already exist."""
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
    """Save a successful snapshot and reset its failure count."""
    now = datetime.now(timezone.utc).isoformat()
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
    """Record a failure without overwriting the last successful payload."""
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
    """Convert a database row into a Python dictionary."""
    result = dict(row)
    result["payload"] = (
        json.loads(result["payload_json"])
        if result["payload_json"] is not None
        else None
    )
    return result


def get_snapshot(dataset, db_path=DEFAULT_DB_PATH):
    """Retrieve one snapshot and its freshness metadata."""
    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM account_snapshots WHERE dataset = ?",
            (dataset,),
        ).fetchone()

    if row is None:
        return None

    return _decode_snapshot(row)


def get_all_snapshots(db_path=DEFAULT_DB_PATH):
    """Return the latest snapshot for every synchronised dataset."""
    with get_connection(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM account_snapshots ORDER BY dataset"
        ).fetchall()

    return {
        row["dataset"]: _decode_snapshot(row)
        for row in rows
    }


def update_worker_health(
    status,
    last_cycle_at=None,
    last_success_at=None,
    last_error=None,
    db_path=DEFAULT_DB_PATH,
):
    """Insert or update the single worker health record."""
    now = datetime.now(timezone.utc).isoformat()

    with get_connection(db_path) as connection:
        connection.execute("""
            INSERT INTO worker_health (
                id, status, started_at, last_cycle_at,
                last_success_at, last_error,
                consecutive_failures, updated_at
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
                last_error = excluded.last_error,
                consecutive_failures = CASE
                    WHEN excluded.last_error IS NULL THEN 0
                    ELSE worker_health.consecutive_failures + 1
                END,
                updated_at = excluded.updated_at
        """, (
            status, now if status == "RUNNING" else None,
            last_cycle_at, last_success_at, last_error,
            last_error, now,
        ))


def get_worker_health(db_path=DEFAULT_DB_PATH):
    """Retrieve the latest worker health record."""
    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM worker_health WHERE id = 1"
        ).fetchone()

    return dict(row) if row else None
