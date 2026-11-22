"""Persistent capability registry for independently configurable WealthPilot features.

A user preference can enable only a capability whose implementation has reached
its declared readiness level. Preferences never promote implementation readiness.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB_PATH = Path("data/capabilities.db")
CAPABILITY_SCHEMA_VERSION = 1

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
    {"id": "segment.nfo_futures", "name": "NFO futures", "group": "Segments", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "segment.nfo_options", "name": "NFO options", "group": "Segments", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "exchange.bse", "name": "BSE", "group": "Exchanges", "readiness": "PLANNED", "default_enabled": False},
    {"id": "exchange.mcx", "name": "MCX commodities", "group": "Exchanges", "readiness": "PLANNED", "default_enabled": False},
    {"id": "market.us", "name": "US markets", "group": "Markets", "readiness": "PLANNED", "default_enabled": False},
    {"id": "strategy.intraday", "name": "Intraday scanner", "group": "Strategies", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "strategy.swing", "name": "Swing scanner", "group": "Strategies", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "strategy.futures", "name": "Futures strategies", "group": "Strategies", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "strategy.options", "name": "Options strategies", "group": "Strategies", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "research.backtesting", "name": "Backtesting and historical research", "group": "Research", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "trading.paper", "name": "Paper trading", "group": "Trading", "readiness": "PAPER_READY", "default_enabled": True},
    {"id": "trading.live", "name": "Live trading", "group": "Trading", "readiness": "PLANNED", "default_enabled": False},
    {"id": "ai.assistant", "name": "AI assistant", "group": "AI", "readiness": "RESEARCH_READY", "default_enabled": True},
    {"id": "ai.opportunity_reports", "name": "AI opportunity reports", "group": "AI", "readiness": "RESEARCH_READY", "default_enabled": True},
)

_REQUIRED_READINESS = {
    "market.india": "DATA_READY",
    "exchange.nse": "DATA_READY",
    "segment.nse_cash": "RESEARCH_READY",
    "segment.nfo_futures": "RESEARCH_READY",
    "segment.nfo_options": "RESEARCH_READY",
    "exchange.bse": "PAPER_READY",
    "exchange.mcx": "PAPER_READY",
    "market.us": "PAPER_READY",
    "strategy.intraday": "RESEARCH_READY",
    "strategy.swing": "RESEARCH_READY",
    "strategy.futures": "RESEARCH_READY",
    "strategy.options": "RESEARCH_READY",
    "research.backtesting": "RESEARCH_READY",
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
            CREATE TABLE IF NOT EXISTS capability_schema_meta (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                schema_version INTEGER NOT NULL,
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
        connection.execute(
            """INSERT OR IGNORE INTO capability_schema_meta
               (id, schema_version, updated_at) VALUES (1, ?, ?)""",
            (CAPABILITY_SCHEMA_VERSION, now),
        )
        schema_row = connection.execute(
            "SELECT schema_version FROM capability_schema_meta WHERE id=1"
        ).fetchone()
        if schema_row is None or schema_row["schema_version"] > CAPABILITY_SCHEMA_VERSION:
            raise RuntimeError("Capability database schema is newer than this WealthPilot build.")
        if schema_row["schema_version"] < CAPABILITY_SCHEMA_VERSION:
            raise RuntimeError("Capability database schema requires a migration before use.")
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
    metadata_by_id = {item["id"]: item for item in CAPABILITIES}
    effective_cache = {}

    def resolve_effective(capability_id, stack=()):
        if capability_id in effective_cache:
            return effective_cache[capability_id]
        if capability_id in stack:
            return False, f"Capability dependency cycle detected at {capability_id}."
        item = metadata_by_id[capability_id]
        enabled = bool(rows[capability_id]["enabled"])
        readiness = item["readiness"]
        required = _REQUIRED_READINESS[capability_id]
        ready = READY_STATES[readiness] >= READY_STATES[required]
        if not ready:
            state = (False, f"Implementation readiness is {readiness}; requires {required}.")
        elif not enabled:
            state = (False, f"{item['name']} is disabled in Settings.")
        else:
            state = (True, None)
            for dependency_id in _CAPABILITY_DEPENDENCIES.get(capability_id, ()):
                dependency_enabled, dependency_reason = resolve_effective(
                    dependency_id, stack + (capability_id,)
                )
                if not dependency_enabled:
                    dependency_name = metadata_by_id[dependency_id]["name"]
                    state = (
                        False,
                        f"Requires {dependency_name}: {dependency_reason}",
                    )
                    break
        effective_cache[capability_id] = state
        return state

    result = []
    for item in CAPABILITIES:
        capability_id = item["id"]
        row = rows[capability_id]
        readiness = item["readiness"]
        required = _REQUIRED_READINESS[capability_id]
        ready = READY_STATES[readiness] >= READY_STATES[required]
        enabled = bool(row["enabled"])
        dependency_ids = _CAPABILITY_DEPENDENCIES.get(capability_id, ())
        dependency_states = []
        for dependency_id in dependency_ids:
            dependency = metadata_by_id[dependency_id]
            dependency_ready = (
                READY_STATES[dependency["readiness"]]
                >= READY_STATES[_REQUIRED_READINESS[dependency_id]]
            )
            dependency_enabled, dependency_reason = resolve_effective(dependency_id)
            dependency_states.append({
                "id": dependency_id,
                "name": dependency["name"],
                "enabled": bool(rows[dependency_id]["enabled"]),
                "ready": dependency_ready,
                "effective_enabled": dependency_enabled,
                "effective_blocked_reason": dependency_reason,
            })
        effective_enabled, effective_reason = resolve_effective(capability_id)
        own_block = None if ready else (
            f"Implementation readiness is {readiness}; requires {required}."
        )
        result.append({
            **item,
            "enabled": enabled,
            "effective_enabled": effective_enabled,
            "ready": ready,
            "required_readiness": required,
            "dependency_ids": list(dependency_ids),
            "dependencies": dependency_states,
            "updated_at": row["updated_at"],
            "blocked_reason": own_block,
            "effective_blocked_reason": effective_reason if enabled else None,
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


class CapabilityError(RuntimeError):
    """Base class for runtime capability enforcement failures."""


class CapabilityDisabledError(CapabilityError):
    """Raised when a user has disabled a required capability."""


class CapabilityNotReadyError(CapabilityError):
    """Raised when implementation readiness does not permit a capability."""


# Runtime dependencies prevent child features from bypassing disabled parents.
_CAPABILITY_DEPENDENCIES = {
    "exchange.nse": ("market.india",),
    "segment.nse_cash": ("market.india", "exchange.nse"),
    "segment.nfo_futures": ("market.india", "exchange.nse"),
    "segment.nfo_options": ("market.india", "exchange.nse"),
    "strategy.intraday": ("market.india", "exchange.nse", "segment.nse_cash"),
    "strategy.swing": ("market.india", "exchange.nse", "segment.nse_cash"),
    "strategy.futures": ("market.india", "exchange.nse", "segment.nfo_futures"),
    "strategy.options": ("market.india", "exchange.nse", "segment.nfo_options"),
    "ai.opportunity_reports": ("ai.assistant",),
}


def get_capability(capability_id, db_path=DEFAULT_DB_PATH):
    """Return one capability with its persisted preference and readiness."""
    rows = {item["id"]: item for item in list_capabilities(db_path)}
    if capability_id not in rows:
        raise KeyError(f"Unknown capability: {capability_id}")
    return rows[capability_id]


def is_capability_enabled(capability_id, db_path=DEFAULT_DB_PATH):
    """Return True only when the capability and all its parents are enabled and ready."""
    require_capability(capability_id, db_path=db_path)
    return True


def require_capability(capability_id, *, db_path=DEFAULT_DB_PATH, _stack=()):
    """Fail closed unless a capability and every transitive dependency are active."""
    if capability_id in _stack:
        raise CapabilityNotReadyError(
            f"Capability dependency cycle detected at {capability_id}."
        )
    capability = get_capability(capability_id, db_path=db_path)
    if not capability["ready"]:
        raise CapabilityNotReadyError(
            capability["blocked_reason"] or f"{capability_id} is not ready."
        )
    if not capability["enabled"]:
        raise CapabilityDisabledError(
            f"{capability_id} ({capability['name']}) is disabled in Settings."
        )
    for dependency_id in _CAPABILITY_DEPENDENCIES.get(capability_id, ()):
        try:
            require_capability(
                dependency_id, db_path=db_path, _stack=_stack + (capability_id,)
            )
        except CapabilityError as exc:
            raise type(exc)(
                f"{capability_id} is unavailable because {dependency_id} is blocked: {exc}"
            ) from exc
    return capability


def require_capabilities(capability_ids, *, db_path=DEFAULT_DB_PATH):
    """Require multiple capabilities in order and return their metadata."""
    return [
        require_capability(capability_id, db_path=db_path)
        for capability_id in capability_ids
    ]
