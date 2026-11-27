"""Persistent, audited runtime controls for WealthPilot operating mode.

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
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=10000")
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


def initialize_runtime_settings(db_path=DB_PATH):
    """Create additive runtime and audit tables; never reset existing settings."""
    with _connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS runtime_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS runtime_settings_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                setting_key TEXT NOT NULL,
                previous_value TEXT,
                new_value TEXT NOT NULL,
                actor TEXT NOT NULL,
                changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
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
        selected = normalize_operating_mode(row["setting_value"]).value
    except ValueError:
        raise RuntimeError("Stored operating mode is invalid; new entries must remain blocked.") from None
    if selected not in SELECTABLE_MODES:
        raise RuntimeError("Stored FULLY_AUTOMATED mode is locked pending pipeline validation.")
    return selected


def set_operating_mode(mode, *, db_path=DB_PATH, actor="system"):
    """Persist an allowed mode and atomically audit every effective change."""
    try:
        selected = normalize_operating_mode(mode).value
    except ValueError as exc:
        raise ValueError(str(exc)) from None
    if selected not in SELECTABLE_MODES:
        raise ValueError("FULLY_AUTOMATED is locked until autonomous pipeline validation is complete.")
    actor_name = str(actor or "").strip()
    if not actor_name or len(actor_name) > 128:
        raise ValueError("A non-empty actor of at most 128 characters is required.")

    initialize_runtime_settings(db_path)
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT setting_value FROM runtime_settings WHERE setting_key='operating_mode'"
        ).fetchone()
        previous = row["setting_value"] if row else None
        if previous != selected:
            connection.execute("""
                INSERT INTO runtime_settings (setting_key, setting_value, updated_at)
                VALUES ('operating_mode', ?, CURRENT_TIMESTAMP)
                ON CONFLICT(setting_key) DO UPDATE SET
                    setting_value=excluded.setting_value,
                    updated_at=CURRENT_TIMESTAMP
            """, (selected,))
            connection.execute("""
                INSERT INTO runtime_settings_audit
                    (setting_key, previous_value, new_value, actor)
                VALUES ('operating_mode', ?, ?, ?)
            """, (previous, selected, actor_name))
        elif row is None:
            # Defensive; previous is normally None in this branch.
            connection.execute(
                "INSERT INTO runtime_settings (setting_key, setting_value) VALUES ('operating_mode', ?)",
                (selected,),
            )
    return selected


def get_runtime_settings_audit(*, limit=100, db_path=DB_PATH):
    """Return newest audited runtime changes; values are configuration, not secrets."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError("limit must be an integer between 1 and 1000.")
    initialize_runtime_settings(db_path)
    with _connect(db_path) as connection:
        rows = connection.execute("""
            SELECT setting_key, previous_value, new_value, actor, changed_at
            FROM runtime_settings_audit
            ORDER BY id DESC LIMIT ?
        """, (limit,)).fetchall()
    return [dict(row) for row in rows]
