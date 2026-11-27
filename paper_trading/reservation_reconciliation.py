"""Crash-recovery reconciliation for shared Paper capital reservations.

The approval inboxes and Paper ledger are separate SQLite databases. This
module reconciles their durable records conservatively; it never places orders.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_LEDGER_DB_PATH
from trading_modes.trade_approval import DEFAULT_DB_PATH as DEFAULT_CASH_APPROVAL_DB_PATH
from trading_modes.derivative_trade_approval import (
    DEFAULT_DB_PATH as DEFAULT_FNO_APPROVAL_DB_PATH,
)


def _proposal_rows(path: str | Path, table: str, *, derivative: bool) -> dict:
    path = Path(path)
    if not path.exists():
        return {}
    with sqlite3.connect(path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        if exists is None:
            return {}
        rows = conn.execute(
            f"SELECT proposal_id,state,execution_status FROM {table}"
        ).fetchall()
    return {
        row["proposal_id"]: {
            "state": row["state"],
            "execution_status": row["execution_status"] or "NOT_EXECUTED",
            "source": "FNO" if derivative else "CASH",
            "db_path": str(path),
        }
        for row in rows
    }


def _fail_unreserved(proposal_id: str, proposal: dict, reason: str) -> bool:
    stamp_reason = "Capital reservation reconciliation: " + reason
    if proposal["source"] == "CASH":
        from trading_modes.trade_approval import fail_unreserved_trade_proposal

        return fail_unreserved_trade_proposal(
            proposal_id, stamp_reason, db_path=proposal["db_path"]
        )
    from trading_modes.derivative_trade_approval import (
        fail_unreserved_derivative_proposal,
    )

    return fail_unreserved_derivative_proposal(
        proposal_id, stamp_reason, db_path=proposal["db_path"]
    )


def reconcile_proposal_capital_reservations(
    *,
    cash_approval_db_path=DEFAULT_CASH_APPROVAL_DB_PATH,
    fno_approval_db_path=DEFAULT_FNO_APPROVAL_DB_PATH,
    ledger_db_path=DEFAULT_LEDGER_DB_PATH,
    repair: bool = True,
) -> dict:
    """Audit and optionally repair reservation/inbox inconsistencies.

    Active PENDING/APPROVED proposals without a reservation are rejected
    (fail-closed), except EXECUTING proposals which are reported for manual
    recovery. ACTIVE reservations for missing/terminal proposals are released;
    ACTIVE reservations for already executed proposals are consumed.
    """
    if not isinstance(repair, bool):
        raise ValueError("repair must be a boolean.")

    proposals = {}
    proposals.update(_proposal_rows(
        cash_approval_db_path, "trade_proposals", derivative=False
    ))
    overlap = set(proposals).intersection(_proposal_rows(
        fno_approval_db_path, "derivative_trade_proposals", derivative=True
    ))
    if overlap:
        raise RuntimeError("Proposal IDs overlap across cash and F&O approval stores.")
    proposals.update(_proposal_rows(
        fno_approval_db_path, "derivative_trade_proposals", derivative=True
    ))

    ledger_path = Path(ledger_db_path)
    if not ledger_path.exists():
        return {
            "ok": not proposals,
            "repair_enabled": repair,
            "checked_proposals": len(proposals),
            "active_reservations": 0,
            "issues": [{
                "type": "LEDGER_MISSING",
                "detail": "Paper ledger database does not exist; no changes were made.",
            }] if proposals else [],
            "actions": [],
        }

    with sqlite3.connect(ledger_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='paper_capital_reservations'"
        ).fetchone()
        if table is None:
            reservations = []
        else:
            reservations = conn.execute(
                "SELECT proposal_id,segment,amount_paise,status "
                "FROM paper_capital_reservations"
            ).fetchall()

    reservation_by_id = {row["proposal_id"]: dict(row) for row in reservations}
    issues = []
    actions = []

    for proposal_id, proposal in proposals.items():
        active_state = proposal["state"] in {"PENDING", "APPROVED"}
        execution = proposal["execution_status"]
        reservation = reservation_by_id.get(proposal_id)
        if active_state and execution == "NOT_EXECUTED":
            if reservation is None or reservation["status"] != "ACTIVE":
                issues.append({
                    "type": "UNRESERVED_ACTIVE_PROPOSAL",
                    "proposal_id": proposal_id,
                    "segment": proposal["source"],
                })
                if repair:
                    changed = _fail_unreserved(
                        proposal_id, proposal,
                        "No ACTIVE shared Paper capital reservation exists.",
                    )
                    if changed:
                        actions.append({
                            "action": "REJECTED_UNRESERVED_PROPOSAL",
                            "proposal_id": proposal_id,
                        })
        elif active_state and execution == "EXECUTING":
            if reservation is None or reservation["status"] != "ACTIVE":
                issues.append({
                    "type": "EXECUTING_WITHOUT_ACTIVE_RESERVATION",
                    "proposal_id": proposal_id,
                    "segment": proposal["source"],
                    "manual_recovery_required": True,
                })

    for proposal_id, reservation in reservation_by_id.items():
        if reservation["status"] != "ACTIVE":
            continue
        proposal = proposals.get(proposal_id)
        if proposal is None:
            issue_type = "ORPHAN_ACTIVE_RESERVATION"
            target_status = "RELEASED"
        elif proposal["state"] in {"REJECTED", "EXPIRED"}:
            issue_type = "TERMINAL_PROPOSAL_HAS_ACTIVE_RESERVATION"
            target_status = "RELEASED"
        elif proposal["execution_status"] == "EXECUTED":
            issue_type = "EXECUTED_PROPOSAL_HAS_ACTIVE_RESERVATION"
            target_status = "CONSUMED"
        else:
            continue
        issues.append({
            "type": issue_type,
            "proposal_id": proposal_id,
            "segment": reservation["segment"],
            "amount_paise": reservation["amount_paise"],
        })
        if repair:
            with sqlite3.connect(ledger_path, timeout=10) as conn:
                cur = conn.execute(
                    "UPDATE paper_capital_reservations SET status=?,"
                    "updated_at=CURRENT_TIMESTAMP WHERE proposal_id=? AND status='ACTIVE'",
                    (target_status, proposal_id),
                )
            if cur.rowcount:
                actions.append({
                    "action": target_status + "_RESERVATION",
                    "proposal_id": proposal_id,
                    "amount_paise": reservation["amount_paise"],
                })

    unresolved = [
        item for item in issues
        if item["type"] == "EXECUTING_WITHOUT_ACTIVE_RESERVATION"
    ]
    return {
        "ok": not issues or (repair and not unresolved),
        "repair_enabled": repair,
        "checked_proposals": len(proposals),
        "active_reservations": sum(
            1 for item in reservation_by_id.values()
            if item["status"] == "ACTIVE"
        ),
        "issues": issues,
        "actions": actions,
    }



def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Audit and repair orphaned WealthPilot Paper capital reservations."
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Report inconsistencies without changing proposal or reservation records.",
    )
    parser.add_argument("--cash-approval-db", default=str(DEFAULT_CASH_APPROVAL_DB_PATH))
    parser.add_argument("--fno-approval-db", default=str(DEFAULT_FNO_APPROVAL_DB_PATH))
    parser.add_argument("--ledger-db", default=str(DEFAULT_LEDGER_DB_PATH))
    args = parser.parse_args()
    result = reconcile_proposal_capital_reservations(
        cash_approval_db_path=args.cash_approval_db,
        fno_approval_db_path=args.fno_approval_db,
        ledger_db_path=args.ledger_db,
        repair=not args.dry_run,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
