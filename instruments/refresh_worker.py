"""Opt-in scheduled Zerodha instrument-master refresh worker.

Refreshes complete NSE and NFO snapshots into the existing instrument store.
It performs read-only broker API calls and never touches Paper balances,
positions, orders, approvals, or execution state.
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone
from pathlib import Path

from brokers.zerodha.client import get_authenticated_client
from instruments.importers.zerodha import ZerodhaInstrumentImporter
from instruments.store import InstrumentStore
from paper_trading.monitor_worker import _ProcessLock


def run_refresh_cycle(*, client=None, store=None):
    """Refresh both supported exchanges; report partial failure explicitly."""
    if client is None:
        client = get_authenticated_client()
    if store is None:
        store = InstrumentStore()

    results = {}
    for exchange in ("NSE", "NFO"):
        try:
            report = ZerodhaInstrumentImporter.fetch_and_refresh(
                client, store, exchange=exchange,
            )
            results[exchange] = {
                "status": "COMPLETED",
                "received": report.received_count,
                "imported": report.imported_count,
                "inserted": report.inserted_count,
                "updated": report.updated_count,
                "unchanged": report.unchanged_count,
                "deactivated": report.deactivated_count,
                "skipped": report.skipped_count,
            }
        except Exception as exc:
            results[exchange] = {
                "status": "FAILED",
                "error": f"{type(exc).__name__}: {str(exc)[:300]}",
            }

    completed = all(item["status"] == "COMPLETED" for item in results.values())
    return {
        "status": "COMPLETED" if completed else "PARTIAL",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "exchanges": results,
        "paper_only": True,
        "broker_orders_placed": 0,
    }


def run_worker(*, interval_seconds=21600, once=False):
    if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int):
        raise ValueError("Instrument refresh interval must be an integer.")
    if not 3600 <= interval_seconds <= 86400:
        raise ValueError("Instrument refresh interval must be between 3600 and 86400 seconds.")

    lock_path = Path("data/instrument_refresh_worker.lock")
    with _ProcessLock(lock_path):
        while True:
            try:
                result = run_refresh_cycle()
                print(
                    f"[{datetime.now(timezone.utc).isoformat()}] "
                    f"INSTRUMENT REFRESH {result['status']} "
                    + " ".join(
                        f"{exchange}={item['status']}"
                        for exchange, item in result["exchanges"].items()
                    ),
                    flush=True,
                )
                for exchange, item in result["exchanges"].items():
                    if item["status"] == "FAILED":
                        print(
                            f"[instrument-refresh] {exchange}: {item['error']}",
                            flush=True,
                        )
            except Exception as exc:
                print(
                    f"[instrument-refresh] ERROR: {type(exc).__name__}: {str(exc)[:300]}",
                    flush=True,
                )
            if once:
                return
            time.sleep(interval_seconds)


def main():
    parser = argparse.ArgumentParser(
        description="WealthPilot scheduled Zerodha NSE/NFO instrument refresh",
    )
    parser.add_argument(
        "--enable", action="store_true",
        help="Explicitly enable recurring read-only instrument refresh.",
    )
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=21600)
    args = parser.parse_args()
    if not args.enable:
        parser.error("Instrument refresh worker is OFF by default; pass --enable explicitly.")
    run_worker(interval_seconds=args.interval, once=args.once)


if __name__ == "__main__":
    main()
