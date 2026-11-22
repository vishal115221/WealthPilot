"""Persistent runtime controls for WealthPilot operating mode.

Only MANUAL and SEMI_AUTOMATED can be selected at runtime. FULLY_AUTOMATED
remains unavailable until its autonomous pipeline is independently validated.
"""
from pathlib import Path
import sqlite3

from trading_modes.operating_policy import normalize_operating_mode

DB_PATH = Path("data/runtime_settings.db")
SELECTABLE_MODES = frozenset({"MANUAL", "SEMI_AUTOMATED"})


def _connect(db_path=DB_PATH):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.execute("PRAGMA busy_timeout=10000")
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


def initialize_runtime_settings(db_path=DB_PATH):
    with _connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS runtime_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)


def get_operating_mode(*, default="MANUAL", db_path=DB_PATH):
    """Return persisted mode, or validated configuration default if unset."""
    fallback = normalize_operating_mode(default).value
    initialize_runtime_settings(db_path)
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT setting_value FROM runtime_settings WHERE setting_key='operating_mode'"
        ).fetchone()
    if row is None:
        return fallback
    try:
        selected = normalize_operating_mode(row[0]).value
    except ValueError:
        raise RuntimeError("Stored operating mode is invalid; new entries must remain blocked.") from None
    if selected not in SELECTABLE_MODES:
        raise RuntimeError("Stored FULLY_AUTOMATED mode is locked pending pipeline validation.")
    return selected


def set_operating_mode(mode, *, db_path=DB_PATH):
    """Persist MANUAL or SEMI_AUTOMATED; reject FULLY_AUTOMATED."""
    try:
        selected = normalize_operating_mode(mode).value
    except ValueError as exc:
        raise ValueError(str(exc)) from None
    if selected not in SELECTABLE_MODES:
        raise ValueError("FULLY_AUTOMATED is locked until autonomous pipeline validation is complete.")
    initialize_runtime_settings(db_path)
    with _connect(db_path) as connection:
        connection.execute("""
            INSERT INTO runtime_settings (setting_key, setting_value, updated_at)
            VALUES ('operating_mode', ?, CURRENT_TIMESTAMP)
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value=excluded.setting_value,
                updated_at=CURRENT_TIMESTAMP
        """, (selected,))
    return selected
