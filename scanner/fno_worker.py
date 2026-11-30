"""Opt-in recurring NSE stock-F&O research and approval-inbox worker.

Runs intraday and swing option research on a schedule. It creates only PENDING
Paper proposals after the existing persisted daily-risk and quote gates pass.
It never approves or executes a proposal and never places broker orders.
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime, time as clock_time
from zoneinfo import ZoneInfo

from paper_trading.ledger import DEFAULT_DB_PATH
from paper_trading.derivative_ledger import get_derivative_daily_risk

IST = ZoneInfo("Asia/Kolkata")


def run_fno_scan_cycle(*, now=None, approval_db_path=None,
                       derivative_db_path=DEFAULT_DB_PATH,
                       capability_db_path=None, scanner_runner=None,
                       progress_callback=None):
    current = datetime.now(IST) if now is None else now
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware.")
    current = current.astimezone(IST)
    if current.weekday() >= 5 or not (
        clock_time(9, 15) <= current.time().replace(tzinfo=None) <= clock_time(15, 30)
    ):
        return {"status": "OUTSIDE_MARKET_SESSION", "runs": [],
                "research_only": True, "execution_performed": False}
    # F&O proposals must follow the same explicit human-approval mode as cash.
    # MANUAL mode must never create unattended approval-inbox proposals.
    from trading_modes.runtime_settings import get_operating_mode
    if get_operating_mode() != "SEMI_AUTOMATED":
        return {"status": "SEMI_AUTOMATED_MODE_REQUIRED", "runs": [],
                "research_only": True, "approval_required": True,
                "execution_performed": False, "broker_orders_placed": 0}
    day = current.date().isoformat()
    daily_risk = get_derivative_daily_risk(day, derivative_db_path)
    if daily_risk is None:
        # Bootstrap the shared derivative Paper schema and opening risk baseline.
        # The risk service refuses a late/missing opening baseline and never
        # fabricates one; the normal monitor refreshes marks on later cycles.
        from paper_trading.derivative_ledger import initialize_derivative_ledger
        initialize_derivative_ledger(None, db_path=derivative_db_path)
        from paper_trading.derivative_risk_worker import run_derivative_risk_cycle
        try:
            run_derivative_risk_cycle(db_path=derivative_db_path, now=current)
        except Exception:
            pass
        daily_risk = get_derivative_daily_risk(day, derivative_db_path)
    if not isinstance(daily_risk, dict) or daily_risk.get("breached") is not False:
        return {"status": "RISK_SNAPSHOT_UNAVAILABLE_OR_BREACHED", "runs": [],
                "research_only": True, "execution_performed": False,
                "risk_snapshot_bootstrapped": daily_risk is not None}

    if scanner_runner is None:
        from scanner.fno_proposal_pipeline import run_zerodha_fno_scan_to_approval_inbox
        scanner_runner = run_zerodha_fno_scan_to_approval_inbox

    runs = []
    for horizon in ("INTRADAY", "SWING"):
        try:
            if progress_callback:
                progress_callback({"horizon": horizon, "stage": "STARTED"})
            kwargs = {
                "horizon": horizon, "now": current, "daily_risk": daily_risk,
                "approval_db_path": approval_db_path,
                "derivative_db_path": derivative_db_path,
                "capability_db_path": capability_db_path,
            }
            if progress_callback:
                kwargs["progress_callback"] = (
                    lambda event, h=horizon: progress_callback({"horizon": h, **event})
                )
            result = scanner_runner(**kwargs)
            runs.append({"horizon": horizon, "status": "COMPLETED", "result": result})
            if progress_callback:
                progress_callback({
                    "horizon": horizon, "stage": "FINISHED",
                    "universe": (result.get("scan") or {}).get("universe_count", 0),
                    "setups": (result.get("scan") or {}).get("setup_count", 0),
                    "candidates": (result.get("scan") or {}).get("candidate_count", 0),
                    "status_counts": (result.get("scan") or {}).get("status_counts", {}),
                    "scan_errors": (result.get("scan") or {}).get("error_count", 0),
                    "proposals_created": (result.get("proposals") or {}).get("created_count", 0),
                    "proposals_skipped": len((result.get("proposals") or {}).get("skipped", [])),
                })
        except Exception as exc:
            runs.append({"horizon": horizon, "status": "FAILED",
                         "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
    return {"status": "COMPLETED" if all(x["status"] == "COMPLETED" for x in runs) else "PARTIAL",
            "runs": runs, "research_only": True, "approval_required": True,
            "execution_performed": False, "broker_orders_placed": 0}


def run_worker(*, interval_seconds=300, once=False,
               approval_db_path=None, derivative_db_path=DEFAULT_DB_PATH):
    if not isinstance(interval_seconds, int) or not 60 <= interval_seconds <= 1800:
        raise ValueError("F&O scan interval must be between 60 and 1800 seconds.")
    from pathlib import Path
    from paper_trading.monitor_worker import _ProcessLock
    lock_path = Path(derivative_db_path).with_suffix(
        Path(derivative_db_path).suffix + ".fno.lock"
    )
    with _ProcessLock(lock_path):
        while True:
            try:
                def report(event):
                    stage = event.get("stage", "PROGRESS")
                    details = " ".join(
                        f"{key}={value}" for key, value in event.items()
                        if key not in {"stage", "horizon"}
                    )
                    print(
                        f"[{datetime.now(IST).isoformat()}] "
                        f"F&O {event.get('horizon', 'WORKER')} {stage} {details}".rstrip(),
                        flush=True,
                    )

                report({"stage": "CYCLE_STARTED"})
                result = run_fno_scan_cycle(
                    approval_db_path=approval_db_path,
                    derivative_db_path=derivative_db_path,
                    progress_callback=report,
                )
                print(f"[{datetime.now(IST).isoformat()}] F&O {result['status']} "
                      f"runs={len(result['runs'])}", flush=True)
                for run in result.get("runs", []):
                    if run.get("status") == "FAILED":
                        print(
                            f"[{datetime.now(IST).isoformat()}] F&O "
                            f"{run.get('horizon')} ERROR {run.get('error')}",
                            flush=True,
                        )
            except Exception as exc:
                print(f"[{datetime.now(IST).isoformat()}] F&O SCAN ERROR: "
                      f"{type(exc).__name__}: {str(exc)[:300]}")
            if once:
                return
            time.sleep(interval_seconds)


def main():
    parser = argparse.ArgumentParser(description="WealthPilot recurring Paper F&O research worker")
    parser.add_argument("--enable", action="store_true",
                        help="Explicitly enable recurring F&O research and PENDING proposals.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=300)
    args = parser.parse_args()
    if not args.enable:
        parser.error("F&O scan worker is OFF by default; pass --enable explicitly.")
    run_worker(interval_seconds=args.interval, once=args.once)


if __name__ == "__main__":
    main()
