"""Human approval inbox for research-generated WealthPilot trade proposals.

This module persists proposals and notification events. Approving a proposal
records consent only; it never places an order. Execution must be performed by
a separate capability-gated paper workflow after fresh deterministic risk checks.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any


DEFAULT_DB_PATH = Path("data/trade_approval.db")
_ALLOWED_STATES = {"PENDING", "APPROVED", "REJECTED", "EXPIRED"}
_ALLOWED_MARKETS = {"NSE"}
_ALLOWED_INSTRUMENT_TYPES = {"CASH", "FUTURE", "OPTION"}
_ALLOWED_HORIZONS = {"INTRADAY", "SWING", "POSITIONAL"}
_MAX_JSON_BYTES = 16_000
DEFAULT_PROPOSAL_MAX_AGE_SECONDS = 900


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_safe(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        raise ValueError("Proposal payload nesting is too deep.")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("Proposal values must be finite.")
        return value
    if isinstance(value, (list, tuple)):
        if len(value) > 100:
            raise ValueError("Proposal lists are too large.")
        return [_json_safe(item, depth + 1) for item in value]
    if isinstance(value, dict):
        if len(value) > 100:
            raise ValueError("Proposal objects are too large.")
        result = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip() or len(key) > 80:
                raise ValueError("Proposal keys must be short non-empty strings.")
            result[key] = _json_safe(item, depth + 1)
        return result
    raise ValueError("Proposal payload must contain JSON-safe values only.")


@dataclass(frozen=True)
class TradeProposal:
    """A candidate for user review, not an order instruction."""

    symbol: str
    strategy_id: str
    market: str
    instrument_type: str
    horizon: str
    direction: str
    score: int
    entry: float
    stop_loss: float
    target: float
    quantity: int
    max_loss_inr: float
    data_source: str
    data_as_of: str
    rationale: tuple[str, ...]
    risk_flags: tuple[str, ...] = ()
    contract: dict | None = None
    legs: tuple[dict, ...] = ()
    research_only: bool = True

    def to_record(self) -> dict:
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError("symbol is required.")
        if not isinstance(self.strategy_id, str) or not self.strategy_id.strip():
            raise ValueError("strategy_id is required.")
        if self.market not in _ALLOWED_MARKETS:
            raise ValueError("Only NSE proposals are enabled in this release.")
        if self.instrument_type not in _ALLOWED_INSTRUMENT_TYPES:
            raise ValueError("Unsupported instrument type.")
        if self.horizon not in _ALLOWED_HORIZONS:
            raise ValueError("Unsupported strategy horizon.")
        if self.direction not in {"LONG", "SHORT", "BUY_CALL", "BUY_PUT", "MULTI_LEG"}:
            raise ValueError("Unsupported proposal direction.")
        if isinstance(self.score, bool) or not isinstance(self.score, int) or not 0 <= self.score <= 100:
            raise ValueError("score must be an integer from 0 to 100.")
        for name in ("entry", "stop_loss", "target", "max_loss_inr"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"{name} must be positive.")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity <= 0:
            raise ValueError("quantity must be a positive integer.")
        if not isinstance(self.data_source, str) or not self.data_source.strip():
            raise ValueError("data_source is required.")
        if "zerodha" not in self.data_source.lower():
            raise ValueError("Only explicitly identified Zerodha data may support proposals.")
        if not isinstance(self.data_as_of, str) or not self.data_as_of.strip():
            raise ValueError("data_as_of timestamp is required.")
        if self.research_only is not True:
            raise ValueError("Trade proposals must remain research-only.")
        if not isinstance(self.rationale, tuple) or any(not isinstance(x, str) or not x.strip() for x in self.rationale):
            raise ValueError("rationale must be a tuple of non-empty strings.")
        if not isinstance(self.risk_flags, tuple) or any(not isinstance(x, str) or not x.strip() for x in self.risk_flags):
            raise ValueError("risk_flags must be a tuple of non-empty strings.")
        if self.instrument_type == "OPTION":
            if not isinstance(self.contract, dict) or not self.contract:
                raise ValueError("Options proposals require explicit contract metadata.")
            if not self.legs:
                raise ValueError("Options proposals require explicit strategy legs.")
        payload = _json_safe(asdict(self))
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > _MAX_JSON_BYTES:
            raise ValueError("Proposal payload is too large.")
        return payload


def initialize_approval_store(db_path=DEFAULT_DB_PATH):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path, timeout=10) as conn:
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("""CREATE TABLE IF NOT EXISTS trade_proposals (
            proposal_id TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('PENDING','APPROVED','REJECTED','EXPIRED')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            decided_by TEXT,
            decision_reason TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS proposal_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proposal_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            delivered_at TEXT
        )""")
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(trade_proposals)")
        }
        if "execution_status" not in columns:
            conn.execute(
                "ALTER TABLE trade_proposals ADD COLUMN execution_status "
                "TEXT NOT NULL DEFAULT 'NOT_EXECUTED'"
            )
        if "execution_order_id" not in columns:
            conn.execute(
                "ALTER TABLE trade_proposals ADD COLUMN execution_order_id INTEGER"
            )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_trade_proposals_state ON trade_proposals(state, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_proposal_notifications_pending ON proposal_notifications(delivered_at, id)")


def _expire_trade_proposal_row(conn, row, now, max_age_seconds):
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or max_age_seconds < 1:
        raise ValueError("max_proposal_age_seconds must be a positive integer.")
    try:
        created = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        reason = "Proposal creation timestamp is missing or invalid."
    else:
        if created.tzinfo is None:
            reason = "Proposal creation timestamp has no timezone."
        else:
            age = (now.astimezone(timezone.utc) - created.astimezone(timezone.utc)).total_seconds()
            reason = (
                "Proposal expired: approval window has elapsed."
                if age > max_age_seconds else
                "Proposal creation timestamp is future-dated."
                if age < -5 else None
            )
    if reason is None:
        return None
    stamp = now.astimezone(timezone.utc).isoformat()
    conn.execute(
        "UPDATE trade_proposals SET state='EXPIRED',updated_at=?,decided_by='SYSTEM',decision_reason=? "
        "WHERE proposal_id=? AND state IN ('PENDING','APPROVED')",
        (stamp, reason, row["proposal_id"]),
    )
    conn.execute(
        "INSERT INTO proposal_notifications(proposal_id,event_type,payload_json,created_at) VALUES(?,?,?,?)",
        (row["proposal_id"], "TRADE_PROPOSAL_EXPIRED", json.dumps({
            "proposal_id": row["proposal_id"], "state": "EXPIRED", "reason": reason,
        }), stamp),
    )
    return reason


def create_trade_proposal(proposal: TradeProposal, db_path=DEFAULT_DB_PATH) -> dict:
    """Persist a new proposal and queue a notification; no broker action occurs."""
    payload = proposal.to_record()
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    proposal_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    now = _utc_now()
    initialize_approval_store(db_path)
    with sqlite3.connect(db_path, timeout=10) as conn:
        conn.execute("PRAGMA busy_timeout=10000")
        cursor = conn.execute(
            "INSERT OR IGNORE INTO trade_proposals "
            "(proposal_id, payload_json, state, created_at, updated_at) "
            "VALUES (?, ?, 'PENDING', ?, ?)",
            (proposal_id, canonical, now, now),
        )
        row = conn.execute("SELECT state, created_at FROM trade_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        # Queue exactly one pending event for a newly inserted proposal. Re-scans
        # of an identical still-pending signal must not spam the inbox.
        if cursor.rowcount == 1:
            conn.execute(
                "INSERT INTO proposal_notifications(proposal_id,event_type,payload_json,created_at) VALUES(?,?,?,?)",
                (proposal_id, "TRADE_PROPOSAL_PENDING", json.dumps({
                    "proposal_id": proposal_id, "symbol": proposal.symbol,
                    "strategy_id": proposal.strategy_id, "score": proposal.score,
                    "action_required": "APPROVE_OR_REJECT",
                }), now),
            )
    return {"proposal_id": proposal_id, "state": row[0], "created_at": row[1], "research_only": True, "execution_performed": False}


def list_trade_proposals(
    *, state="PENDING", limit=100, db_path=DEFAULT_DB_PATH, now=None,
    max_proposal_age_seconds=DEFAULT_PROPOSAL_MAX_AGE_SECONDS, ledger_db_path=None,
) -> list[dict]:
    if state is not None and state not in _ALLOWED_STATES:
        raise ValueError("Unsupported proposal state.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    current = datetime.now(timezone.utc) if now is None else now
    initialize_approval_store(db_path)
    expired_ids = []
    with sqlite3.connect(db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            "SELECT * FROM trade_proposals WHERE state IN ('PENDING','APPROVED') "
            "AND execution_status='NOT_EXECUTED'"
        ).fetchall()
        for row in active:
            if _expire_trade_proposal_row(conn, row, current, max_proposal_age_seconds):
                expired_ids.append(row["proposal_id"])
        if state is None:
            rows = conn.execute("SELECT * FROM trade_proposals ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM trade_proposals WHERE state=? ORDER BY created_at DESC LIMIT ?", (state, limit)).fetchall()
    if expired_ids:
        from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_LEDGER_DB_PATH
        from paper_trading.capital_reservations import release_proposal_capital
        reservation_db = DEFAULT_LEDGER_DB_PATH if ledger_db_path is None else ledger_db_path
        for expired_id in expired_ids:
            release_proposal_capital(expired_id, db_path=reservation_db)
    return [{
        "proposal_id": row["proposal_id"], "proposal": json.loads(row["payload_json"]),
        "state": row["state"], "created_at": row["created_at"], "updated_at": row["updated_at"],
        "decided_by": row["decided_by"], "decision_reason": row["decision_reason"],
        "execution_status": row["execution_status"] if "execution_status" in row.keys() else "NOT_EXECUTED",
        "execution_order_id": row["execution_order_id"] if "execution_order_id" in row.keys() else None,
        "execution_performed": row["execution_status"] == "EXECUTED",
    } for row in rows]


def decide_trade_proposal(
    proposal_id: str, decision: str, *, decided_by: str, reason: str = "",
    db_path=DEFAULT_DB_PATH, ledger_db_path=None, now=None,
    max_proposal_age_seconds=DEFAULT_PROPOSAL_MAX_AGE_SECONDS,
) -> dict:
    """Record explicit approval/rejection. Approval never executes the proposal."""
    if not isinstance(proposal_id, str) or len(proposal_id) != 64:
        raise ValueError("A valid proposal_id is required.")
    decision = decision.strip().upper() if isinstance(decision, str) else ""
    if decision not in {"APPROVE", "REJECT"}:
        raise ValueError("decision must be APPROVE or REJECT.")
    if not isinstance(decided_by, str) or not decided_by.strip():
        raise ValueError("decided_by is required.")
    if not isinstance(reason, str) or len(reason) > 1000:
        raise ValueError("reason must be text up to 1000 characters.")
    current = datetime.now(timezone.utc) if now is None else now
    if not isinstance(current, datetime) or current.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    initialize_approval_store(db_path)
    stamp = current.astimezone(timezone.utc).isoformat()
    new_state = "APPROVED" if decision == "APPROVE" else "REJECTED"
    expiration_reason = None
    decision_error = None
    with sqlite3.connect(db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM trade_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        if row is None:
            raise KeyError("Trade proposal was not found.")
        if row["state"] == "PENDING":
            expiration_reason = _expire_trade_proposal_row(
                conn, row, current, max_proposal_age_seconds
            )
        if expiration_reason:
            decision_error = expiration_reason
        elif row["state"] != "PENDING":
            decision_error = f"Proposal is already {row['state']} and cannot be changed."
        else:
            conn.execute(
                "UPDATE trade_proposals SET state=?,updated_at=?,decided_by=?,decision_reason=? WHERE proposal_id=? AND state='PENDING'",
                (new_state, stamp, decided_by.strip(), reason.strip(), proposal_id),
            )
            conn.execute(
                "INSERT INTO proposal_notifications(proposal_id,event_type,payload_json,created_at) VALUES(?,?,?,?)",
                (proposal_id, "TRADE_PROPOSAL_" + new_state, json.dumps({
                    "proposal_id": proposal_id, "state": new_state,
                    "execution_performed": False,
                }), stamp),
            )
    if expiration_reason or new_state == "REJECTED":
        from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_LEDGER_DB_PATH
        from paper_trading.capital_reservations import release_proposal_capital
        release_proposal_capital(
            proposal_id,
            db_path=DEFAULT_LEDGER_DB_PATH if ledger_db_path is None else ledger_db_path,
        )
    if decision_error:
        raise RuntimeError(decision_error)
    return {"proposal_id": proposal_id, "state": new_state, "decided_at": stamp, "execution_performed": False}


def fail_unreserved_trade_proposal(proposal_id: str, reason: str, *, db_path=DEFAULT_DB_PATH) -> bool:
    """Fail closed when a newly-created proposal cannot reserve shared capital."""
    if not isinstance(proposal_id, str) or len(proposal_id) != 64:
        raise ValueError("A valid proposal_id is required.")
    detail = str(reason).strip()[:900] or "Capital reservation failed."
    stamp = _utc_now()
    initialize_approval_store(db_path)
    with sqlite3.connect(db_path, timeout=10) as conn:
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE trade_proposals SET state='REJECTED',updated_at=?,decided_by='SYSTEM',"
            "decision_reason=? WHERE proposal_id=? AND state IN ('PENDING','APPROVED') AND execution_status='NOT_EXECUTED'",
            (stamp, "Capital reservation failed: " + detail, proposal_id),
        )
        if cur.rowcount:
            conn.execute(
                "INSERT INTO proposal_notifications(proposal_id,event_type,payload_json,created_at) VALUES(?,?,?,?)",
                (proposal_id, "TRADE_PROPOSAL_REJECTED", json.dumps({
                    "proposal_id": proposal_id, "state": "REJECTED",
                    "reason": "Capital reservation failed: " + detail,
                }), stamp),
            )
    return cur.rowcount == 1


def list_pending_notifications(*, limit=100, db_path=DEFAULT_DB_PATH) -> list[dict]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    initialize_approval_store(db_path)
    with sqlite3.connect(db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM proposal_notifications WHERE delivered_at IS NULL ORDER BY id LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def mark_notification_delivered(notification_id: int, *, db_path=DEFAULT_DB_PATH) -> None:
    if isinstance(notification_id, bool) or not isinstance(notification_id, int) or notification_id <= 0:
        raise ValueError("notification_id must be a positive integer.")
    initialize_approval_store(db_path)
    with sqlite3.connect(db_path, timeout=10) as conn:
        conn.execute(
            "UPDATE proposal_notifications SET delivered_at=? WHERE id=? AND delivered_at IS NULL",
            (_utc_now(), notification_id),
        )

def get_approved_trade_proposal(
    proposal_id: str, *, db_path=DEFAULT_DB_PATH, now=None,
    max_proposal_age_seconds=DEFAULT_PROPOSAL_MAX_AGE_SECONDS,
    ledger_db_path=None,
) -> dict:
    """Return a current, approved, integrity-checked proposal; never executes it."""
    if not isinstance(proposal_id, str) or len(proposal_id) != 64:
        raise ValueError("A valid proposal_id is required.")
    current = datetime.now(timezone.utc) if now is None else now
    if not isinstance(current, datetime) or current.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    initialize_approval_store(db_path)
    expiration_reason = None
    with sqlite3.connect(db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM trade_proposals WHERE proposal_id=?",
            (proposal_id,),
        ).fetchone()
        if row is None:
            raise KeyError("Trade proposal was not found.")
        if row["state"] == "APPROVED" and row["execution_status"] == "NOT_EXECUTED":
            expiration_reason = _expire_trade_proposal_row(
                conn, row, current, max_proposal_age_seconds
            )
        if expiration_reason is None and row["state"] != "APPROVED":
            raise RuntimeError(
                f"Proposal must be APPROVED before execution; current state is {row['state']}."
            )
        payload_json = row["payload_json"]
        actual_id = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        if actual_id != proposal_id:
            raise RuntimeError("Proposal integrity check failed; execution blocked.")
    if expiration_reason:
        from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_LEDGER_DB_PATH
        from paper_trading.capital_reservations import release_proposal_capital
        release_proposal_capital(
            proposal_id,
            db_path=DEFAULT_LEDGER_DB_PATH if ledger_db_path is None else ledger_db_path,
        )
        raise RuntimeError(expiration_reason)
    return {
        "proposal_id": proposal_id,
        "proposal": json.loads(payload_json),
        "state": row["state"],
        "decided_by": row["decided_by"],
        "execution_status": row["execution_status"],
        "execution_order_id": row["execution_order_id"],
    }


def mark_trade_proposal_executed(
    proposal_id: str, order_id: int, *, db_path=DEFAULT_DB_PATH
) -> dict:
    """Record the ledger-confirmed simulated fill; safe to retry after a crash."""
    if not isinstance(proposal_id, str) or len(proposal_id) != 64:
        raise ValueError("A valid proposal_id is required.")
    if isinstance(order_id, bool) or not isinstance(order_id, int) or order_id <= 0:
        raise ValueError("order_id must be a positive integer.")
    initialize_approval_store(db_path)
    now = _utc_now()
    with sqlite3.connect(db_path, timeout=10) as conn:
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT state, execution_status, execution_order_id "
            "FROM trade_proposals WHERE proposal_id=?",
            (proposal_id,),
        ).fetchone()
        if row is None:
            raise KeyError("Trade proposal was not found.")
        if row[0] != "APPROVED":
            raise RuntimeError("Only an approved proposal can be marked executed.")
        if row[1] == "EXECUTED":
            if row[2] != order_id:
                raise RuntimeError("Proposal is already linked to a different paper order.")
            return {"proposal_id": proposal_id, "execution_status": "EXECUTED", "order_id": order_id}
        conn.execute(
            "UPDATE trade_proposals SET execution_status='EXECUTED', "
            "execution_order_id=?, updated_at=? WHERE proposal_id=? "
            "AND state='APPROVED' AND execution_status='NOT_EXECUTED'",
            (order_id, now, proposal_id),
        )
        conn.execute(
            "INSERT INTO proposal_notifications"
            "(proposal_id,event_type,payload_json,created_at) VALUES(?,?,?,?)",
            (proposal_id, "TRADE_PROPOSAL_EXECUTED", json.dumps({
                "proposal_id": proposal_id,
                "execution_status": "EXECUTED",
                "order_id": order_id,
            }), now),
        )
    return {"proposal_id": proposal_id, "execution_status": "EXECUTED", "order_id": order_id}

