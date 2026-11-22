"""Persistent per-strategy enable/disable preferences.

Strategy preferences are independent from parent market capabilities. A strategy
is usable only when its own preference and the parent horizon capability are active.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from config.capabilities import require_capability

DEFAULT_DB_PATH = Path("data/strategy_preferences.db")

STRATEGY_PREFERENCES = (
    {"strategy_id": "swing.trend_following", "horizon": "SWING", "capability_id": "strategy.swing", "default_enabled": True},
    {"strategy_id": "swing.ma_crossover", "horizon": "SWING", "capability_id": "strategy.swing", "default_enabled": True},
    {"strategy_id": "swing.breakout", "horizon": "SWING", "capability_id": "strategy.swing", "default_enabled": True},
    {"strategy_id": "swing.pullback", "horizon": "SWING", "capability_id": "strategy.swing", "default_enabled": True},
    {"strategy_id": "swing.rsi_momentum", "horizon": "SWING", "capability_id": "strategy.swing", "default_enabled": True},
    {"strategy_id": "swing.macd_momentum", "horizon": "SWING", "capability_id": "strategy.swing", "default_enabled": True},
    {"strategy_id": "swing.mean_reversion", "horizon": "SWING", "capability_id": "strategy.swing", "default_enabled": True},
    {"strategy_id": "swing.relative_strength", "horizon": "SWING", "capability_id": "strategy.swing", "default_enabled": True},
    {"strategy_id": "intraday.vwap_breakout", "horizon": "INTRADAY", "capability_id": "strategy.intraday", "default_enabled": True},
    {"strategy_id": "intraday.opening_range_breakout", "horizon": "INTRADAY", "capability_id": "strategy.intraday", "default_enabled": True},
    {"strategy_id": "intraday.volume_breakout", "horizon": "INTRADAY", "capability_id": "strategy.intraday", "default_enabled": True},
    {"strategy_id": "intraday.prior_day_levels", "horizon": "INTRADAY", "capability_id": "strategy.intraday", "default_enabled": True},
)
_METADATA = {item["strategy_id"]: item for item in STRATEGY_PREFERENCES}


def _connect(db_path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def initialize_strategy_preferences(db_path=DEFAULT_DB_PATH):
    with _connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS strategy_preferences (
                strategy_id TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
                updated_at TEXT NOT NULL,
                updated_by TEXT NOT NULL
            )
        """)
        now = datetime.now(timezone.utc).isoformat()
        conn.executemany(
            """INSERT OR IGNORE INTO strategy_preferences
               (strategy_id, enabled, updated_at, updated_by) VALUES (?, ?, ?, ?)""",
            [(item["strategy_id"], int(item["default_enabled"]), now, "system")
             for item in STRATEGY_PREFERENCES],
        )


def list_strategy_preferences(*, db_path=DEFAULT_DB_PATH, horizon=None):
    initialize_strategy_preferences(db_path)
    normalized = horizon.upper() if isinstance(horizon, str) else None
    with _connect(db_path) as conn:
        rows = {row[0]: row for row in conn.execute(
            "SELECT strategy_id, enabled, updated_at, updated_by FROM strategy_preferences"
        )}
    result = []
    for strategy_id, metadata in _METADATA.items():
        if normalized and metadata["horizon"] != normalized:
            continue
        row = rows[strategy_id]
        result.append({
            **metadata, "enabled": bool(row[1]), "updated_at": row[2],
            "updated_by": row[3],
        })
    return result


def set_strategy_enabled(strategy_id, enabled, *, actor="user", db_path=DEFAULT_DB_PATH,
                         capability_db_path=None):
    if strategy_id not in _METADATA:
        raise KeyError(f"Unknown strategy: {strategy_id}")
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean.")
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("actor must be a non-empty string.")
    metadata = _METADATA[strategy_id]
    if enabled:
        kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
        require_capability(metadata["capability_id"], **kwargs)
    initialize_strategy_preferences(db_path)
    now = datetime.now(timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """UPDATE strategy_preferences
               SET enabled=?, updated_at=?, updated_by=? WHERE strategy_id=?""",
            (int(enabled), now, actor.strip(), strategy_id),
        )
    return next(item for item in list_strategy_preferences(db_path=db_path)
                if item["strategy_id"] == strategy_id)


def enabled_strategy_ids(horizon, *, db_path=DEFAULT_DB_PATH,
                         capability_db_path=None):
    normalized = horizon.strip().upper() if isinstance(horizon, str) else ""
    if normalized not in {"SWING", "INTRADAY"}:
        raise ValueError("horizon must be SWING or INTRADAY.")
    capability_id = "strategy.swing" if normalized == "SWING" else "strategy.intraday"
    kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capability(capability_id, **kwargs)
    return tuple(item["strategy_id"] for item in
                 list_strategy_preferences(db_path=db_path, horizon=normalized)
                 if item["enabled"])
