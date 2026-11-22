"""Persistent capability registry for independently configurable WealthPilot features.

A user preference can enable only a capability whose implementation has reached
its declared readiness level. Preferences never promote implementation readiness.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB_PATH = Path("data/capabilities.db")

READY_STATES = {
    "PLANNED": 0,
    "ADAPTER_READY": 1,
    "DATA_READY": 2,
    "RESEARCH_READY": 3,
    "PAPER_READY": 4,
    "LIVE_READY": 5,
}

# These are deliberately conservative current readiness declarations.
# A future adapter must update readiness only alongside implementation and tests.
CAPABILITIES = (
    {"id": "market.india", "name": "India market", "group": "Markets", "readiness": "DATA_READY", "default_enabled": True},
    {"id": "exchange.nse", "name": "NSE", "group": "Exchanges", "readiness": "DATA_READY", "default_enabled": True},
    {"id": "segment.nse_cash", "name": "NSE cash equities", "group": "Segments", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "segment.nfo_futures", "name": "NFO futures", "group": "Segments", "readiness": "PLANNED", "default_enabled": False},
    {"id": "segment.nfo_options", "name": "NFO options", "group": "Segments", "readiness": "PLANNED", "default_enabled": False},
    {"id": "exchange.bse", "name": "BSE", "group": "Exchanges", "readiness": "PLANNED", "default_enabled": False},
    {"id": "exchange.mcx", "name": "MCX commodities", "group": "Exchanges", "readiness": "PLANNED", "default_enabled": False},
    {"id": "market.us", "name": "US markets", "group": "Markets", "readiness": "PLANNED", "default_enabled": False},
    {"id": "strategy.intraday", "name": "Intraday scanner", "group": "Strategies", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "strategy.swing", "name": "Swing scanner", "group": "Strategies", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "strategy.futures", "name": "Futures strategies", "group": "Strategies", "readiness": "PLANNED", "default_enabled": False},
    {"id": "strategy.options", "name": "Options strategies", "group": "Strategies", "readiness": "PLANNED", "default_enabled": False},
    {"id": "trading.paper", "name": "Paper trading", "group": "Trading", "readiness": "PAPER_READY", "default_enabled": True},
    {"id": "trading.live", "name": "Live trading", "group": "Trading", "readiness": "PLANNED", "default_enabled": False},
    {"id": "ai.assistant", "name": "AI assistant", "group": "AI", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "ai.opportunity_reports", "name": "AI opportunity reports", "group": "AI", "readiness": "RESEARCH_READY", "default_enabled": True},
)

_REQUIRED_READINESS = {
    "market.india": "DATA_READY",
    "exchange.nse": "DATA_READY",
    "segment.nse_cash": "RESEARCH_READY",
    "segment.nfo_futures": "PAPER_READY",
    "segment.nfo_options": "PAPER_READY",
    "exchange.bse": "PAPER_READY",
    "exchange.mcx": "PAPER_READY",
    "market.us": "PAPER_READY",
    "strategy.intraday": "RESEARCH_READY",
    "strategy.swing": "RESEARCH_READY",
    "strategy.futures": "PAPER_READY",
    "strategy.options": "PAPER_READY",
    "trading.paper": "PAPER_READY",
    "trading.live": "LIVE_READY",
    "ai.assistant": "RESEARCH_READY",
    "ai.opportunity_reports": "RESEARCH_READY",
}


def _connect(db_path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=10000")
    return connection


def initialize_registry(db_path=DEFAULT_DB_PATH):
    """Create registry tables and seed defaults without overwriting preferences."""
    with _connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS capability_preferences (
                capability_id TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                updated_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS capability_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                capability_id TEXT NOT NULL,
                previous_enabled INTEGER,
                new_enabled INTEGER NOT NULL,
                actor TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        now = datetime.now(timezone.utc).isoformat()
        connection.executemany(
            """INSERT OR IGNORE INTO capability_preferences
               (capability_id, enabled, updated_at) VALUES (?, ?, ?)""",
            [(item["id"], int(item["default_enabled"]), now) for item in CAPABILITIES],
        )


def list_capabilities(db_path=DEFAULT_DB_PATH):
    initialize_registry(db_path)
    with _connect(db_path) as connection:
        rows = {
            row["capability_id"]: row
            for row in connection.execute("SELECT * FROM capability_preferences")
        }
    result = []
    for item in CAPABILITIES:
        row = rows[item["id"]]
        readiness = item["readiness"]
        required = _REQUIRED_READINESS[item["id"]]
        ready = READY_STATES[readiness] >= READY_STATES[required]
        result.append({
            **item,
            "enabled": bool(row["enabled"]),
            "ready": ready,
            "required_readiness": required,
            "updated_at": row["updated_at"],
            "blocked_reason": None if ready else (
                f"Implementation readiness is {readiness}; requires {required}."
            ),
        })
    return result


def set_capability_enabled(capability_id, enabled, *, actor="user", db_path=DEFAULT_DB_PATH):
    """Persist a user preference; enabling an unready capability is rejected."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean.")
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("actor must be a non-empty string.")
    capability = next((item for item in CAPABILITIES if item["id"] == capability_id), None)
    if capability is None:
        raise KeyError(f"Unknown capability: {capability_id}")
    required = _REQUIRED_READINESS[capability_id]
    if enabled and READY_STATES[capability["readiness"]] < READY_STATES[required]:
        raise RuntimeError(
            f"{capability['name']} cannot be enabled: "
            f"{capability['readiness']} readiness; requires {required}."
        )

    initialize_registry(db_path)
    now = datetime.now(timezone.utc).isoformat()
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT enabled FROM capability_preferences WHERE capability_id=?",
            (capability_id,),
        ).fetchone()
        previous = bool(row["enabled"])
        connection.execute(
            """UPDATE capability_preferences SET enabled=?, updated_at=?
               WHERE capability_id=?""",
            (int(enabled), now, capability_id),
        )
        if previous != enabled:
            connection.execute(
                """INSERT INTO capability_audit
                   (capability_id, previous_enabled, new_enabled, actor, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (capability_id, int(previous), int(enabled), actor.strip(), now),
            )
    return next(item for item in list_capabilities(db_path) if item["id"] == capability_id)
