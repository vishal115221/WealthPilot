"""Dedicated human-approval workflow for NFO derivative Paper entries.

This is intentionally separate from the NSE cash proposal factory. Approval is
consent only; execution revalidates the quote, risk controls and capability gate.
A claimed execution is fail-closed: a process crash after claim requires manual
reconciliation rather than risking a duplicate fill.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid
from contextlib import contextmanager

from paper_trading.instrument_models import PaperInstrument
from paper_trading.derivative_ledger import DEFAULT_DB_PATH as DEFAULT_DERIVATIVE_LEDGER_DB_PATH


DEFAULT_DB_PATH = Path("data/derivative_trade_approval.db")
_ALLOWED_KINDS = {"FUTURE", "OPTION"}
_ALLOWED_STYLES = {"INTRADAY", "SWING"}
_MAX_PAYLOAD_BYTES = 12000
DEFAULT_PROPOSAL_MAX_AGE_SECONDS = 900


def _now():
    return datetime.now(timezone.utc).isoformat()


def _canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class DerivativeTradeProposal:
    instrument: PaperInstrument
    lots: int
    stop_price: str
    data_source: str
    data_as_of: str
    rationale: tuple[str, ...]
    risk_flags: tuple[str, ...] = ()
    futures_margin_per_lot: str | None = None
    strategy_version: str = "derivative-v1"
    research_only: bool = True
    target_price: str | None = None
    estimated_entry_price: str | None = None

    def to_record(self):
        item = self.instrument
        if not isinstance(item, PaperInstrument) or item.kind not in _ALLOWED_KINDS:
            raise ValueError("A validated NFO futures/options instrument is required.")
        item.validate_lot_quantity(self.lots)
        stop = item.validate_price(self.stop_price)
        target = item.validate_price(self.target_price) if self.target_price is not None else None
        estimated_entry = (
            item.validate_price(self.estimated_entry_price)
            if self.estimated_entry_price is not None else None
        )
        if item.kind == "OPTION":
            if estimated_entry is not None and estimated_entry <= stop:
                raise ValueError("Long-option estimated entry must be above the protective stop.")
            if target is not None and target <= stop:
                raise ValueError("Long-option target must be above the protective stop.")
            if target is not None and estimated_entry is not None and target <= estimated_entry:
                raise ValueError("Long-option target must be above the estimated entry.")
        elif target is not None or estimated_entry is not None:
            raise ValueError("Target and estimated entry prices are currently supported for option proposals only.")
        if not isinstance(self.data_source, str) or "zerodha" not in self.data_source.lower():
            raise ValueError("Proposal data_source must identify Zerodha.")
        if not isinstance(self.data_as_of, str) or not self.data_as_of.strip():
            raise ValueError("A data_as_of timestamp is required.")
        try:
            stamp = datetime.fromisoformat(self.data_as_of.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("data_as_of must be an ISO timestamp.") from None
        if stamp.tzinfo is None:
            raise ValueError("data_as_of must include a timezone.")
        if not isinstance(self.rationale, tuple) or not self.rationale or any(not isinstance(x, str) or not x.strip() for x in self.rationale):
            raise ValueError("At least one rationale item is required.")
        if not isinstance(self.risk_flags, tuple) or any(not isinstance(x, str) or not x.strip() for x in self.risk_flags):
            raise ValueError("risk_flags must be a tuple of non-empty strings.")
        if self.research_only is not True:
            raise ValueError("Derivative proposals must remain research-only.")
        margin = self.futures_margin_per_lot
        if item.kind == "FUTURE":
            if margin is None or Decimal(str(margin)) <= 0:
                raise ValueError("Futures proposals require a positive estimated margin per lot.")
        elif margin is not None:
            raise ValueError("Options proposals must not specify futures margin.")
        payload = {
            "market": "NSE", "exchange": "NFO", "instrument_kind": item.kind,
            "symbol": item.symbol, "strategy": item.strategy,
            "holding_style": item.holding_style, "lot_size": item.lot_size,
            "underlying": str(item.underlying).upper(), "expiry": item.expiry.isoformat(),
            "strike": str(item.strike) if item.strike is not None else None,
            "option_right": item.option_right, "lots": self.lots,
            "stop_price": str(stop), "target_price": str(target) if target is not None else None,
            "estimated_entry_price": str(estimated_entry) if estimated_entry is not None else None,
            "futures_margin_per_lot": str(margin) if margin is not None else None,
            "data_source": self.data_source.strip(), "data_as_of": stamp.isoformat(),
            "rationale": list(self.rationale), "risk_flags": list(self.risk_flags),
            "strategy_version": self.strategy_version, "research_only": True,
        }
        encoded = _canonical(payload)
        if len(encoded.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
            raise ValueError("Derivative proposal payload is too large.")
        return payload


def _connect(db_path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def initialize_derivative_approval_store(db_path=DEFAULT_DB_PATH):
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS derivative_trade_proposals (
            proposal_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('PENDING','APPROVED','REJECTED','EXPIRED')),
            execution_status TEXT NOT NULL DEFAULT 'NOT_EXECUTED'
              CHECK(execution_status IN ('NOT_EXECUTED','EXECUTING','EXECUTED')),
            execution_order_id INTEGER, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, decided_by TEXT, decision_reason TEXT
        )""")
        # Existing databases have a CHECK constraint that predates EXPIRED.
        # Rebuild the table transactionally while preserving all proposal rows.
        schema = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='derivative_trade_proposals'"
        ).fetchone()[0]
        if "'EXPIRED'" not in schema:
            conn.execute("ALTER TABLE derivative_trade_proposals RENAME TO derivative_trade_proposals_legacy")
            conn.execute("""CREATE TABLE derivative_trade_proposals (
                proposal_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('PENDING','APPROVED','REJECTED','EXPIRED')),
                execution_status TEXT NOT NULL DEFAULT 'NOT_EXECUTED'
                  CHECK(execution_status IN ('NOT_EXECUTED','EXECUTING','EXECUTED')),
                execution_order_id INTEGER, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, decided_by TEXT, decision_reason TEXT
            )""")
            conn.execute("""INSERT INTO derivative_trade_proposals
                (proposal_id,payload_json,state,execution_status,execution_order_id,
                 created_at,updated_at,decided_by,decision_reason)
                SELECT proposal_id,payload_json,state,execution_status,execution_order_id,
                       created_at,updated_at,decided_by,decision_reason
                FROM derivative_trade_proposals_legacy""")
            conn.execute("DROP TABLE derivative_trade_proposals_legacy")
        conn.execute("""CREATE TABLE IF NOT EXISTS derivative_proposal_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id TEXT NOT NULL,
            event_type TEXT NOT NULL, payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_derivative_proposals_state ON derivative_trade_proposals(state, created_at)")


def _proposal_expiration_reason(payload, now, max_age_seconds):
    from zoneinfo import ZoneInfo

    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or max_age_seconds < 1:
        raise ValueError("max_proposal_age_seconds must be a positive integer.")
    try:
        data_as_of = datetime.fromisoformat(str(payload["data_as_of"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return "Proposal market-data timestamp is missing or invalid."
    if data_as_of.tzinfo is None:
        return "Proposal market-data timestamp has no timezone."
    age = (now.astimezone(timezone.utc) - data_as_of.astimezone(timezone.utc)).total_seconds()
    if age < -5:
        return "Proposal market-data timestamp is future-dated."
    if age > max_age_seconds:
        return f"Proposal expired: market data is older than {max_age_seconds} seconds."
    try:
        expiry = date.fromisoformat(str(payload["expiry"]))
    except (KeyError, TypeError, ValueError):
        return "Proposal contract expiry is missing or invalid."
    if expiry < now.astimezone(ZoneInfo("Asia/Kolkata")).date():
        return "Proposal expired: NFO contract expiry date has passed."
    return None


def _expire_proposal_row(conn, row, now, max_age_seconds):
    payload = json.loads(row["payload_json"])
    reason = _proposal_expiration_reason(payload, now, max_age_seconds)
    if reason is None:
        return None
    conn.execute(
        "UPDATE derivative_trade_proposals SET state='EXPIRED',updated_at=?,"
        "decided_by='SYSTEM',decision_reason=? WHERE proposal_id=? AND state IN ('PENDING','APPROVED')",
        (now.astimezone(timezone.utc).isoformat(), reason, row["proposal_id"]),
    )
    conn.execute(
        "INSERT INTO derivative_proposal_events(proposal_id,event_type,payload_json,created_at) "
        "VALUES(?,?,?,?)",
        (row["proposal_id"], "EXPIRED",
         _canonical({"proposal_id": row["proposal_id"], "reason": reason}),
         now.astimezone(timezone.utc).isoformat()),
    )
    return reason


@contextmanager
def derivative_proposal_pipeline_lock(db_path=DEFAULT_DB_PATH, *, lease_seconds=1800):
    """Serialize scanner-to-inbox runs across processes using a SQLite lease.

    The lease is acquired with BEGIN IMMEDIATE, so competing processes cannot
    both own it. A crashed process leaves a bounded lease that expires safely.
    """
    if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or lease_seconds < 30:
        raise ValueError("lease_seconds must be an integer of at least 30.")
    owner = uuid.uuid4().hex
    lock_name = "fno_scan_to_approval_inbox"
    now = datetime.now(timezone.utc)
    expires = now.timestamp() + lease_seconds
    expires_at = datetime.fromtimestamp(expires, timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS derivative_pipeline_locks (
            lock_name TEXT PRIMARY KEY, owner TEXT NOT NULL, expires_at TEXT NOT NULL
        )""")
        row = conn.execute(
            "SELECT owner,expires_at FROM derivative_pipeline_locks WHERE lock_name=?",
            (lock_name,),
        ).fetchone()
        if row is not None:
            try:
                lock_expiry = datetime.fromisoformat(row[1])
            except (TypeError, ValueError):
                lock_expiry = datetime.min.replace(tzinfo=timezone.utc)
            if lock_expiry.tzinfo is None:
                lock_expiry = lock_expiry.replace(tzinfo=timezone.utc)
            if lock_expiry > now:
                raise RuntimeError("Another F&O scan-to-approval run is already in progress.")
            conn.execute("DELETE FROM derivative_pipeline_locks WHERE lock_name=?", (lock_name,))
        conn.execute(
            "INSERT INTO derivative_pipeline_locks(lock_name,owner,expires_at) VALUES(?,?,?)",
            (lock_name, owner, expires_at),
        )
    try:
        yield
    finally:
        with _connect(db_path) as conn:
            conn.execute(
                "DELETE FROM derivative_pipeline_locks WHERE lock_name=? AND owner=?",
                (lock_name, owner),
            )


def create_derivative_trade_proposal(proposal: DerivativeTradeProposal, db_path=DEFAULT_DB_PATH):
    payload = proposal.to_record()
    encoded = _canonical(payload)
    proposal_id = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    now = _now()
    initialize_derivative_approval_store(db_path)
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "INSERT OR IGNORE INTO derivative_trade_proposals "
            "(proposal_id,payload_json,state,created_at,updated_at) VALUES(?,?,'PENDING',?,?)",
            (proposal_id, encoded, now, now),
        )
        if cur.rowcount:
            conn.execute("INSERT INTO derivative_proposal_events(proposal_id,event_type,payload_json,created_at) VALUES(?,?,?,?)",
                         (proposal_id, "PENDING", _canonical({"proposal_id": proposal_id}), now))
        row = conn.execute("SELECT state,created_at FROM derivative_trade_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
    return {"proposal_id": proposal_id, "state": row[0], "created_at": row[1],
            "research_only": True, "execution_performed": False}


def fail_unreserved_derivative_proposal(proposal_id, reason, *, db_path=DEFAULT_DB_PATH):
    """Fail closed when an F&O proposal cannot reserve shared Paper capital."""
    if not isinstance(proposal_id, str) or len(proposal_id) != 64:
        raise ValueError("A valid proposal_id is required.")
    detail = str(reason).strip()[:900] or "Capital reservation failed."
    stamp = _now()
    initialize_derivative_approval_store(db_path)
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE derivative_trade_proposals SET state='REJECTED',updated_at=?,"
            "decided_by='SYSTEM',decision_reason=? WHERE proposal_id=? "
            "AND state IN ('PENDING','APPROVED') AND execution_status='NOT_EXECUTED'",
            (stamp, "Capital reservation failed: " + detail, proposal_id),
        )
        if cur.rowcount:
            conn.execute(
                "INSERT INTO derivative_proposal_events(proposal_id,event_type,payload_json,created_at) "
                "VALUES(?,?,?,?)",
                (proposal_id, "REJECTED", _canonical({
                    "proposal_id": proposal_id, "state": "REJECTED",
                    "reason": "Capital reservation failed: " + detail,
                }), stamp),
            )
    return cur.rowcount == 1


def list_derivative_trade_proposals(
    *, state="PENDING", limit=100, db_path=DEFAULT_DB_PATH,
    now=None, max_proposal_age_seconds=DEFAULT_PROPOSAL_MAX_AGE_SECONDS,
    ledger_db_path=None,
):
    if state not in {None, "PENDING", "APPROVED", "REJECTED", "EXPIRED"}:
        raise ValueError("Unsupported proposal state.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    current = datetime.now(timezone.utc) if now is None else now
    initialize_derivative_approval_store(db_path)
    expired_ids = []
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            "SELECT * FROM derivative_trade_proposals "
            "WHERE state IN ('PENDING','APPROVED') AND execution_status='NOT_EXECUTED'"
        ).fetchall()
        for row in active:
            if _expire_proposal_row(conn, row, current, max_proposal_age_seconds):
                expired_ids.append(row["proposal_id"])
        query = "SELECT * FROM derivative_trade_proposals"
        args = ()
        if state is not None:
            query += " WHERE state=?"
            args = (state,)
        rows = conn.execute(query + " ORDER BY created_at DESC LIMIT ?", (*args, limit)).fetchall()
    if expired_ids:
        from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_LEDGER_DB_PATH
        from paper_trading.capital_reservations import release_proposal_capital
        reservation_db = DEFAULT_LEDGER_DB_PATH if ledger_db_path is None else ledger_db_path
        for expired_id in expired_ids:
            release_proposal_capital(expired_id, db_path=reservation_db)
    return [{"proposal_id": r["proposal_id"], "proposal": json.loads(r["payload_json"]),
             "state": r["state"], "execution_status": r["execution_status"],
             "execution_order_id": r["execution_order_id"], "decided_by": r["decided_by"],
             "decision_reason": r["decision_reason"], "created_at": r["created_at"]}
            for r in rows]


def decide_derivative_trade_proposal(
    proposal_id, decision, *, decided_by, reason="", db_path=DEFAULT_DB_PATH,
    now=None, max_proposal_age_seconds=DEFAULT_PROPOSAL_MAX_AGE_SECONDS,
    ledger_db_path=None,
):
    if not isinstance(proposal_id, str) or len(proposal_id) != 64:
        raise ValueError("A valid proposal_id is required.")
    decision = decision.strip().upper() if isinstance(decision, str) else ""
    if decision not in {"APPROVE", "REJECT"}:
        raise ValueError("decision must be APPROVE or REJECT.")
    if not isinstance(decided_by, str) or not decided_by.strip():
        raise ValueError("decided_by is required.")
    if not isinstance(reason, str) or len(reason) > 1000:
        raise ValueError("reason must be text up to 1000 characters.")
    initialize_derivative_approval_store(db_path)
    state = "APPROVED" if decision == "APPROVE" else "REJECTED"
    current = datetime.now(timezone.utc) if now is None else now
    if not isinstance(current, datetime) or current.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    stamp = current.astimezone(timezone.utc).isoformat()
    expiration_reason = None
    decision_error = None
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM derivative_trade_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        if row is None:
            raise KeyError("Derivative proposal was not found.")
        if row["state"] == "PENDING":
            expiration_reason = _expire_proposal_row(conn, row, current, max_proposal_age_seconds)
        if expiration_reason:
            decision_error = expiration_reason
        elif row["state"] != "PENDING":
            decision_error = f"Proposal is already {row['state']} and cannot be changed."
        else:
            conn.execute("UPDATE derivative_trade_proposals SET state=?,updated_at=?,decided_by=?,decision_reason=? WHERE proposal_id=? AND state='PENDING'",
                         (state, stamp, decided_by.strip(), reason.strip(), proposal_id))
            conn.execute("INSERT INTO derivative_proposal_events(proposal_id,event_type,payload_json,created_at) VALUES(?,?,?,?)",
                         (proposal_id, state, _canonical({"proposal_id": proposal_id, "state": state}), stamp))
    from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_LEDGER_DB_PATH
    from paper_trading.capital_reservations import release_proposal_capital
    reservation_db = DEFAULT_LEDGER_DB_PATH if ledger_db_path is None else ledger_db_path
    if expiration_reason or state == "REJECTED":
        release_proposal_capital(proposal_id, db_path=reservation_db)
    if decision_error:
        raise RuntimeError(decision_error)
    return {"proposal_id": proposal_id, "state": state, "execution_performed": False}


def _claim_approved_proposal(
    proposal_id, db_path, *, now,
    max_proposal_age_seconds=DEFAULT_PROPOSAL_MAX_AGE_SECONDS,
    ledger_db_path=None,
):
    initialize_derivative_approval_store(db_path)
    expiration_reason = None
    payload_json = None
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM derivative_trade_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        if row is None:
            raise KeyError("Derivative proposal was not found.")
        payload_json = row["payload_json"]
        if hashlib.sha256(payload_json.encode("utf-8")).hexdigest() != proposal_id:
            raise RuntimeError("Derivative proposal integrity check failed.")
        if row["state"] != "APPROVED":
            raise RuntimeError(f"Proposal must be APPROVED; current state is {row['state']}.")
        if row["execution_status"] != "NOT_EXECUTED":
            raise RuntimeError(f"Proposal execution is already {row['execution_status']}; duplicate execution blocked.")
        expiration_reason = _expire_proposal_row(conn, row, now, max_proposal_age_seconds)
        if expiration_reason is None:
            conn.execute(
                "UPDATE derivative_trade_proposals SET execution_status='EXECUTING',updated_at=? "
                "WHERE proposal_id=? AND execution_status='NOT_EXECUTED'",
                (now.astimezone(timezone.utc).isoformat(), proposal_id),
            )
    if expiration_reason:
        from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_LEDGER_DB_PATH
        from paper_trading.capital_reservations import release_proposal_capital
        release_proposal_capital(
            proposal_id,
            db_path=DEFAULT_LEDGER_DB_PATH if ledger_db_path is None else ledger_db_path,
        )
        raise RuntimeError(expiration_reason)
    return json.loads(payload_json)


def execute_approved_derivative_paper_proposal(
    proposal_id, *, quote, now, fee_rate=0.001, max_quote_age_seconds=10,
    max_spread_fraction=0.02, db_path=DEFAULT_DB_PATH,
    ledger_db_path=None, capability_db_path=None, runtime_db_path=None,
    max_proposal_age_seconds=DEFAULT_PROPOSAL_MAX_AGE_SECONDS,
):
    """Claim and execute once, recovering an already-committed Paper fill on retry.

    The derivative ledger and approval store are separate databases. The ledger's
    proposal marker is authoritative for whether a Paper fill committed; this
    function repairs the approval state after a crash between those commits.
    """
    from datetime import date
    from paper_trading.derivative_execution import (
        execute_derivative_paper_order,
        get_derivative_proposal_execution,
        _DERIVATIVE_ENTRY_AUTHORIZATION_TOKEN,
    )
    from trading_modes.operating_policy import EntryPath

    # If the Paper ledger committed before a process crash, recover that exact
    # fill and repair the approval record instead of creating a second order.
    prior = get_derivative_proposal_execution(proposal_id, ledger_db_path or DEFAULT_DERIVATIVE_LEDGER_DB_PATH)
    if prior is not None:
        initialize_derivative_approval_store(db_path)
        with _connect(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT state, execution_status, execution_order_id "
                "FROM derivative_trade_proposals WHERE proposal_id=?",
                (proposal_id,),
            ).fetchone()
            if row is None:
                raise KeyError("Derivative proposal was not found.")
            if row[0] != "APPROVED":
                raise RuntimeError(f"Proposal must be APPROVED; current state is {row[0]}.")
            if row[1] == "EXECUTED" and row[2] != prior["order_id"]:
                raise RuntimeError("Approval order ID does not match the committed Paper fill.")
            conn.execute(
                "UPDATE derivative_trade_proposals SET execution_status='EXECUTED', "
                "execution_order_id=?, updated_at=? WHERE proposal_id=?",
                (prior["order_id"], _now(), proposal_id),
            )
            conn.execute(
                "INSERT INTO derivative_proposal_events(proposal_id,event_type,payload_json,created_at) "
                "VALUES(?,?,?,?)",
                (proposal_id, "EXECUTION_RECOVERED",
                 _canonical({"proposal_id": proposal_id, "order_id": prior["order_id"]}), _now()),
            )
        return {**prior, "proposal_id": proposal_id, "execution_status": "EXECUTED"}

    payload = _claim_approved_proposal(
        proposal_id, db_path, now=now,
        max_proposal_age_seconds=max_proposal_age_seconds,
        ledger_db_path=ledger_db_path,
    )
    instrument = PaperInstrument(
        symbol=payload["symbol"], exchange=payload["exchange"],
        kind=payload["instrument_kind"], strategy=payload["strategy"],
        lot_size=payload["lot_size"], underlying=payload["underlying"],
        expiry=date.fromisoformat(payload["expiry"]),
        strike=payload["strike"], option_right=payload["option_right"],
        holding_style=payload["holding_style"],
    )
    kwargs = {"db_path": ledger_db_path} if ledger_db_path is not None else {}
    if capability_db_path is not None:
        kwargs["capability_db_path"] = capability_db_path
    if runtime_db_path is not None:
        kwargs["runtime_db_path"] = runtime_db_path
    try:
        result = execute_derivative_paper_order(
            instrument, side="BUY", lots=payload["lots"], quote=quote, now=now,
            fee_rate=fee_rate, stop_price=payload["stop_price"],
            target_price=payload.get("target_price"),
            max_quote_age_seconds=max_quote_age_seconds,
            max_spread_fraction=max_spread_fraction,
            futures_margin_per_lot=payload["futures_margin_per_lot"],
            strategy_version=payload["strategy_version"],
            entry_path=EntryPath.APPROVAL,
            authorization_token=_DERIVATIVE_ENTRY_AUTHORIZATION_TOKEN,
            proposal_id=proposal_id,
            **kwargs,
        )
    except Exception:
        with _connect(db_path) as conn:
            conn.execute("UPDATE derivative_trade_proposals SET execution_status='NOT_EXECUTED',updated_at=? WHERE proposal_id=? AND execution_status='EXECUTING'",
                         (_now(), proposal_id))
        raise
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE derivative_trade_proposals SET execution_status='EXECUTED',execution_order_id=?,updated_at=? WHERE proposal_id=? AND execution_status='EXECUTING'",
                     (result["order_id"], _now(), proposal_id))
        conn.execute("INSERT INTO derivative_proposal_events(proposal_id,event_type,payload_json,created_at) VALUES(?,?,?,?)",
                     (proposal_id, "EXECUTED", _canonical({"proposal_id": proposal_id, "order_id": result["order_id"]}), _now()))
    return {**result, "proposal_id": proposal_id, "execution_status": "EXECUTED"}
