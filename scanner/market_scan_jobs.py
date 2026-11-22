"""SQLite-backed background jobs for full-universe market scans.

Workers are process-local daemon threads. Job status/results survive Streamlit
reruns in the same process; a process restart marks interrupted jobs failed
rather than pretending they completed.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading
import uuid

DB_PATH = Path("data/market_scan_jobs.db")
_LOCK = threading.Lock()
_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wealthpilot-market-scan")
_FUTURES = {}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _connect(db_path=DB_PATH):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def initialize_jobs(db_path=DB_PATH):
    with _connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS market_scan_jobs (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                progress_completed INTEGER NOT NULL DEFAULT 0,
                progress_total INTEGER NOT NULL DEFAULT 0,
                current_symbol TEXT,
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            UPDATE market_scan_jobs
            SET status='FAILED', error='Worker process restarted before completion.',
                updated_at=?
            WHERE status IN ('QUEUED','RUNNING')
        """, (_now(),))


def _serialize(value):
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if hasattr(value, "__dict__"):
        return value.__dict__
    if hasattr(value, "isoformat"):
        return value.isoformat()
    raise TypeError(f"Cannot serialize {type(value).__name__} in scan result.")


def _update(job_id, db_path, **fields):
    allowed = {"status", "progress_completed", "progress_total", "current_symbol",
               "result_json", "error"}
    updates = {key: value for key, value in fields.items() if key in allowed}
    if not updates:
        return
    updates["updated_at"] = _now()
    assignments = ", ".join(f"{key}=?" for key in updates)
    with _connect(db_path) as conn:
        conn.execute(
            f"UPDATE market_scan_jobs SET {assignments} WHERE job_id=?",
            (*updates.values(), job_id),
        )


def create_market_scan_job(*, db_path=DB_PATH):
    initialize_jobs(db_path)
    job_id = uuid.uuid4().hex
    now = _now()
    with _connect(db_path) as conn:
        conn.execute(
            """INSERT INTO market_scan_jobs
               (job_id,status,created_at,updated_at) VALUES (?,'QUEUED',?,?)""",
            (job_id, now, now),
        )
    return job_id


def run_market_scan_job(job_id, instruments, *, db_path=DB_PATH,
                        candle_fetcher=None, benchmark_frame=None,
                        strategy_performance=None, capability_db_path=None):
    """Submit a full NSE scan to the single-worker queue and return its job ID."""
    initialize_jobs(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM market_scan_jobs WHERE job_id=?", (job_id,)
        ).fetchone()
    if row is None:
        raise KeyError(f"Unknown market scan job: {job_id}")
    with _LOCK:
        existing = _FUTURES.get(job_id)
        if existing is not None:
            return job_id

        def worker():
            try:
                _update(job_id, db_path, status="RUNNING")
                from scanner.full_market_scan import run_full_nse_multi_strategy_scan

                def progress(event):
                    _update(
                        job_id, db_path,
                        progress_completed=event["completed"],
                        progress_total=event["total"],
                        current_symbol=event["symbol"],
                    )

                result = run_full_nse_multi_strategy_scan(
                    instruments,
                    candle_fetcher=candle_fetcher,
                    benchmark_frame=benchmark_frame,
                    strategy_performance=strategy_performance,
                    progress_callback=progress,
                    capability_db_path=capability_db_path,
                )
                encoded = json.dumps(result, default=_serialize, allow_nan=False)
                _update(job_id, db_path, status="COMPLETED",
                        result_json=encoded, error=None)
            except Exception as exc:
                _update(job_id, db_path, status="FAILED", error=str(exc))
            finally:
                with _LOCK:
                    _FUTURES.pop(job_id, None)

        _FUTURES[job_id] = _EXECUTOR.submit(worker)
    return job_id


def get_market_scan_job(job_id, *, db_path=DB_PATH):
    initialize_jobs(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM market_scan_jobs WHERE job_id=?", (job_id,)
        ).fetchone()
    if row is None:
        raise KeyError(f"Unknown market scan job: {job_id}")
    result = dict(row)
    result["result"] = json.loads(result.pop("result_json")) if result.get("result_json") else None
    return result
