"""Read-only reconciliation of proposal approvals against Paper ledger fills.

This module never creates databases, changes proposal states, or writes ledger
records. It reports mismatches for an operator to review; it does not retry or
create orders.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_PAPER_LEDGER_DB_PATH
from trading_modes.trade_approval import DEFAULT_DB_PATH as DEFAULT_CASH_APPROVAL_DB_PATH
from trading_modes.derivative_trade_approval import (
    DEFAULT_DB_PATH as DEFAULT_DERIVATIVE_APPROVAL_DB_PATH,
)


def _read_only_connection(path):
    """Open an existing SQLite database without creating or mutating it."""
    resolved = Path(path).resolve()
    if not resolved.is_file():
        return None
    uri = "file:" + quote(resolved.as_posix(), safe="/:") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _load_approvals(path, table):
    connection = _read_only_connection(path)
    if connection is None:
        return [], False
    try:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        if exists is None:
            return [], False
        rows = connection.execute(
            f"SELECT proposal_id, state, execution_status, execution_order_id "
            f"FROM {table} ORDER BY created_at, proposal_id"
        ).fetchall()
        return [dict(row) for row in rows], True
    finally:
        connection.close()


def _load_ledger_markers(path, table):
    connection = _read_only_connection(path)
    if connection is None:
        return {}
    try:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        if exists is None:
            return {}
        rows = connection.execute(
            f"SELECT proposal_id, order_id FROM {table} ORDER BY proposal_id"
        ).fetchall()
        return {row["proposal_id"]: row["order_id"] for row in rows}
    finally:
        connection.close()


def _classify(approval, ledger_order_id):
    status = approval["execution_status"] or "NOT_EXECUTED"
    approval_order_id = approval["execution_order_id"]

    if ledger_order_id is not None:
        if status == "EXECUTED":
            if approval_order_id != ledger_order_id:
                return "ORDER_ID_MISMATCH"
            return "CONSISTENT_EXECUTED"
        return "LEDGER_COMMITTED_APPROVAL_NOT_SYNCED"

    if status == "EXECUTED":
        return "APPROVAL_EXECUTED_LEDGER_MISSING"
    if status == "EXECUTING":
        return "EXECUTION_IN_PROGRESS_OR_INTERRUPTED"
    if approval["state"] == "APPROVED":
        return "APPROVED_NOT_EXECUTED"
    return "NOT_EXECUTABLE"


def reconcile_paper_executions(
    *,
    cash_approval_db_path=DEFAULT_CASH_APPROVAL_DB_PATH,
    derivative_approval_db_path=DEFAULT_DERIVATIVE_APPROVAL_DB_PATH,
    paper_ledger_db_path=DEFAULT_PAPER_LEDGER_DB_PATH,
):
    """Compare both approval stores with their corresponding Paper ledger markers.

    Results are observational only. In particular, interrupted or mismatched
    records are flagged, never automatically retried or repaired.
    """
    cash_approvals, cash_store_available = _load_approvals(
        cash_approval_db_path, "trade_proposals"
    )
    derivative_approvals, derivative_store_available = _load_approvals(
        derivative_approval_db_path, "derivative_trade_proposals"
    )
    cash_markers = _load_ledger_markers(
        paper_ledger_db_path, "paper_proposal_executions"
    )
    derivative_markers = _load_ledger_markers(
        paper_ledger_db_path, "paper_derivative_proposal_executions"
    )

    records = []
    for asset_class, approvals, markers, store_available in (
        ("CASH", cash_approvals, cash_markers, cash_store_available),
        ("DERIVATIVE", derivative_approvals, derivative_markers, derivative_store_available),
    ):
        approval_ids = set()
        for approval in approvals:
            proposal_id = approval["proposal_id"]
            approval_ids.add(proposal_id)
            ledger_order_id = markers.get(proposal_id)
            records.append({
                "proposal_id": proposal_id,
                "asset_class": asset_class,
                "approval_state": approval["state"],
                "approval_execution_status": approval["execution_status"],
                "approval_order_id": approval["execution_order_id"],
                "ledger_order_id": ledger_order_id,
                "reconciliation_status": _classify(approval, ledger_order_id),
            })

        # A ledger marker with no corresponding approval row is surfaced for
        # manual review. A missing approval store is distinguished from a
        # present store so operators do not mistake missing visibility for proof
        # that the approval record was deleted.
        for proposal_id, ledger_order_id in markers.items():
            if proposal_id in approval_ids:
                continue
            records.append({
                "proposal_id": proposal_id,
                "asset_class": asset_class,
                "approval_state": None,
                "approval_execution_status": None,
                "approval_order_id": None,
                "ledger_order_id": ledger_order_id,
                "approval_store_available": store_available,
                "reconciliation_status": "LEDGER_MARKER_WITHOUT_VISIBLE_APPROVAL",
            })

    counts = {}
    for record in records:
        key = record["reconciliation_status"]
        counts[key] = counts.get(key, 0) + 1

    return {
        "read_only": True,
        "total_proposals": len(records),
        "counts": counts,
        "records": records,
    }
