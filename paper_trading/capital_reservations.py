"""Shared cash-capital reservations for cash and NFO Paper proposals.

Reservations live in the same SQLite database as the Paper account so every
segment observes one serialized balance. This module never places broker orders.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def _paise(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Reservation amount must be numeric.") from None
    if not amount.is_finite() or amount <= 0:
        raise ValueError("Reservation amount must be finite and positive.")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _ensure(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS paper_capital_reservations (
            proposal_id TEXT PRIMARY KEY,
            segment TEXT NOT NULL CHECK(segment IN ('CASH','FNO')),
            amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
            status TEXT NOT NULL CHECK(status IN ('ACTIVE','RELEASED','CONSUMED')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)


def reserve_proposal_capital(proposal_id, segment, amount, *, db_path):
    """Atomically reserve capital; repeated identical requests are idempotent."""
    import sqlite3
    from pathlib import Path
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(proposal_id, str) or len(proposal_id) != 64:
        raise ValueError("A valid proposal ID is required.")
    segment = str(segment).strip().upper()
    if segment not in {"CASH", "FNO"}:
        raise ValueError("Unsupported reservation segment.")
    amount_paise = _paise(amount)
    with sqlite3.connect(path, timeout=10) as conn:
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        _ensure(conn)
        prior = conn.execute(
            "SELECT segment,amount_paise,status FROM paper_capital_reservations WHERE proposal_id=?",
            (proposal_id,),
        ).fetchone()
        if prior and prior[2] == "ACTIVE":
            if prior[0] != segment or prior[1] != amount_paise:
                raise RuntimeError("Proposal already has a different active capital reservation.")
            return {"proposal_id": proposal_id, "reserved_inr": amount_paise / 100, "reused": True}
        account = conn.execute(
            "SELECT available_cash_paise FROM paper_account WHERE id=1"
        ).fetchone()
        if account is None:
            raise RuntimeError("Shared Paper account is not initialized.")
        active = conn.execute(
            "SELECT COALESCE(SUM(amount_paise),0) FROM paper_capital_reservations WHERE status='ACTIVE' AND proposal_id<>?",
            (proposal_id,),
        ).fetchone()[0]
        if active + amount_paise > int(account[0]):
            raise ValueError("Insufficient unreserved shared Paper cash for this proposal.")
        conn.execute("""
            INSERT INTO paper_capital_reservations(proposal_id,segment,amount_paise,status)
            VALUES(?,?,?,'ACTIVE')
            ON CONFLICT(proposal_id) DO UPDATE SET
                segment=excluded.segment, amount_paise=excluded.amount_paise,
                status='ACTIVE', updated_at=CURRENT_TIMESTAMP
        """, (proposal_id, segment, amount_paise))
    return {"proposal_id": proposal_id, "reserved_inr": amount_paise / 100, "reused": False}


def release_proposal_capital(proposal_id, *, db_path, status="RELEASED"):
    """Release a rejected/expired reservation or consume it after a fill."""
    import sqlite3
    from pathlib import Path
    if status not in {"RELEASED", "CONSUMED"}:
        raise ValueError("Reservation terminal status is invalid.")
    path = Path(db_path)
    if not path.exists():
        return False
    with sqlite3.connect(path, timeout=10) as conn:
        conn.execute("PRAGMA busy_timeout=10000")
        _ensure(conn)
        cur = conn.execute(
            "UPDATE paper_capital_reservations SET status=?,updated_at=CURRENT_TIMESTAMP WHERE proposal_id=? AND status='ACTIVE'",
            (status, proposal_id),
        )
    return cur.rowcount == 1


def active_reserved_paise(connection, *, exclude_proposal_id=None):
    """Return active shared reservations using the caller's ledger transaction."""
    _ensure(connection)
    if exclude_proposal_id is None:
        row = connection.execute(
            "SELECT COALESCE(SUM(amount_paise),0) FROM paper_capital_reservations WHERE status='ACTIVE'"
        ).fetchone()
    else:
        row = connection.execute(
            "SELECT COALESCE(SUM(amount_paise),0) FROM paper_capital_reservations WHERE status='ACTIVE' AND proposal_id<>?",
            (exclude_proposal_id,),
        ).fetchone()
    return int(row[0])
