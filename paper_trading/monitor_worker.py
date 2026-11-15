"""Opt-in unattended Paper trailing-stop monitor.

Reads Zerodha market data only. All executions are simulated in the local
Paper ledger; this module never submits broker orders.
Run explicitly with: python -m paper_trading.monitor_worker --enable
"""
import argparse
import time
from tempfile import TemporaryDirectory
from datetime import datetime, time as clock_time
from pathlib import Path
from zoneinfo import ZoneInfo

from paper_trading.ledger import (
    DEFAULT_DB_PATH,
    initialize_ledger,
    record_paper_risk_event,
)
from paper_trading.execution import get_paper_positions, _execute_paper_order

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_INTERVAL_SECONDS = 30
ATR_REFRESH_SECONDS = 300
_ATR_CACHE = {}
_ATR_CACHE_AT = None
_ATR_CACHE_KEYS = frozenset()
_ATR_CACHE_DB = None


def _market_session_open(now):
    local = now.astimezone(IST)
    return local.weekday() < 5 and clock_time(9, 15) <= local.time().replace(tzinfo=None) <= clock_time(15, 30)


def _audit(event_type, reason, db_path, details=None):
    record_paper_risk_event(
        event_type, "SYSTEM", "NSE", "WORKER", reason,
        details=details or {}, db_path=db_path,
    )


def run_monitoring_cycle(*, db_path=DEFAULT_DB_PATH, now=None, client=None, atr_builder=None):
    """Run one fail-closed monitoring cycle; injectable client/time for tests."""
    current = datetime.now(IST) if now is None else now
    if current.tzinfo is None:
        current = current.replace(tzinfo=IST)
    current = current.astimezone(IST)

    positions = get_paper_positions(db_path)
    if not positions:
        _audit("WORKER_HEARTBEAT", "NO_OPEN_POSITIONS", db_path)
        return {"status": "IDLE", "positions": 0, "paper_only": True}

    if not _market_session_open(current):
        _audit("WORKER_HEARTBEAT", "MARKET_SESSION_CLOSED", db_path,
               {"open_positions": len(positions)})
        return {"status": "OUTSIDE_MARKET_HOURS", "positions": len(positions), "paper_only": True}

    if client is None:
        from brokers.zerodha.client import get_authenticated_client
        client = get_authenticated_client()

    # ATR failures are recorded by the ATR builder. The stop service still
    # checks hard stop breaches before requiring ATR data.
    if atr_builder is None:
        from data.zerodha_trailing_atr import build_paper_position_atrs
        atr_builder = build_paper_position_atrs
    from paper_trading.trailing_stop_service import update_paper_trailing_stops

    global _ATR_CACHE, _ATR_CACHE_AT, _ATR_CACHE_KEYS, _ATR_CACHE_DB
    position_keys = frozenset(
        f'{item["exchange"]}:{item["symbol"]}' for item in positions
    )
    db_identity = str(Path(db_path).resolve())
    if _ATR_CACHE_DB != db_identity:
        _ATR_CACHE = {}
        _ATR_CACHE_AT = None
        _ATR_CACHE_KEYS = frozenset()
        _ATR_CACHE_DB = db_identity
    refresh_atr = (
        _ATR_CACHE_AT is None
        or (current - _ATR_CACHE_AT).total_seconds() >= ATR_REFRESH_SECONDS
        or not position_keys.issubset(_ATR_CACHE_KEYS)
    )
    if refresh_atr:
        atr_result = atr_builder(client, positions, now=current)
        _ATR_CACHE = dict(atr_result["atr_by_instrument"])
        _ATR_CACHE_AT = current
        _ATR_CACHE_KEYS = position_keys
        atr_skipped = atr_result["skipped"]
    else:
        atr_skipped = []

    result = update_paper_trailing_stops(
        client, _ATR_CACHE,
        now=current, db_path=db_path, apply=True,
    )
    result["skipped"].extend(atr_skipped)
    _audit("WORKER_HEARTBEAT", "CYCLE_COMPLETED", db_path, {
        "positions_seen": len(positions),
        "stops_updated": len(result["updated"]),
        "unchanged": len(result["unchanged"]),
        "skipped": len(result["skipped"]),
        "paper_only": True,
        "broker_orders_placed": 0,
    })
    return {
        "status": "COMPLETED",
        "positions": len(positions),
        "result": result,
        "paper_only": True,
        "broker_orders_placed": 0,
    }


def run_offline_self_test():
    """Exercise a complete stop-tightening cycle against an isolated temp ledger."""
    class FakeQuoteClient:
        def quote(self, instruments):
            return {
                instrument: {
                    "last_price": 110.0,
                    "timestamp": "2026-11-16 10:00:00",
                }
                for instrument in instruments
            }

    fixed_now = datetime(2026, 11, 16, 10, 0, 30, tzinfo=IST)
    with TemporaryDirectory(prefix="wealthpilot-paper-monitor-") as folder:
        db_path = Path(folder) / "self_test.db"
        initialize_ledger(60_000, db_path)
        _execute_paper_order(
            "INFY", "NSE", "BUY", 10, 100,
            fee_rate=0, stop_price=95, strategy="INTRADAY",
            db_path=db_path,
        )
        outcome = run_monitoring_cycle(
            db_path=db_path,
            now=fixed_now,
            client=FakeQuoteClient(),
            atr_builder=lambda client, positions, now: {
                "atr_by_instrument": {"NSE:INFY": 3.0},
                "skipped": [],
            },
        )
        positions = get_paper_positions(db_path)
        if outcome["status"] != "COMPLETED" or len(positions) != 1:
            raise RuntimeError("Offline monitor self-test did not complete safely.")
        if positions[0]["stop_price"] != 105.0:
            raise RuntimeError(
                f"Expected Paper stop to tighten to 105.00, got {positions[0]['stop_price']}."
            )
        if outcome["broker_orders_placed"] != 0:
            raise RuntimeError("Offline self-test unexpectedly reported broker orders.")
        return {
            "status": "SELF_TEST_PASSED",
            "instrument": "NSE:INFY",
            "initial_stop": 95.0,
            "market_price": 110.0,
            "new_stop": positions[0]["stop_price"],
            "paper_only": True,
            "broker_orders_placed": 0,
        }


class _ProcessLock:
    """Cross-platform exclusive lock; OS releases it if the process exits."""
    def __init__(self, path):
        self.path = Path(path)
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        if self.handle.seek(0, 2) == 0:
            self.handle.write(b"0")
            self.handle.flush()
        self.handle.seek(0)
        try:
            if __import__("os").name == "nt":
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.handle.close()
            self.handle = None
            raise RuntimeError("Another Paper monitoring worker already holds the lock.") from exc
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.handle is not None:
            if __import__("os").name == "nt":
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()


def run_worker(*, db_path=DEFAULT_DB_PATH, interval_seconds=DEFAULT_INTERVAL_SECONDS, once=False):
    if not isinstance(interval_seconds, int) or not 10 <= interval_seconds <= 300:
        raise ValueError("Polling interval must be between 10 and 300 seconds.")
    lock_path = Path(db_path).with_suffix(Path(db_path).suffix + ".monitor.lock")
    with _ProcessLock(lock_path):
        _audit("WORKER_STARTED", "PAPER_MONITOR_STARTED", db_path, {
            "interval_seconds": interval_seconds, "once": once,
        })
        try:
            while True:
                try:
                    outcome = run_monitoring_cycle(db_path=db_path)
                    print(f"[{datetime.now(IST).isoformat()}] {outcome['status']}: {outcome['positions']} position(s)")
                except Exception as exc:
                    # Fail closed: no new entries, no guessed prices, no broker orders.
                    message = f"{type(exc).__name__}: {str(exc)[:300]}"
                    _audit("WORKER_ERROR", message, db_path)
                    print(f"[{datetime.now(IST).isoformat()}] MONITORING ERROR: {message}")
                if once:
                    break
                time.sleep(interval_seconds)
        finally:
            _audit("WORKER_STOPPED", "PAPER_MONITOR_STOPPED", db_path)


def main():
    parser = argparse.ArgumentParser(description="WealthPilot Paper stop monitor")
    parser.add_argument("--enable", action="store_true",
                        help="Explicitly opt in to unattended Paper monitoring.")
    parser.add_argument("--once", action="store_true",
                        help="Run one monitoring cycle and exit.")
    parser.add_argument("--self-test", action="store_true",
                        help="Run an offline stop-monitor test in a temporary Paper ledger.")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS,
                        help="Polling interval in seconds (10-300, default 30).")
    args = parser.parse_args()
    if args.self_test:
        print(run_offline_self_test())
        return
    if not args.enable:
        parser.error("Monitoring is OFF by default. Use --self-test or pass --enable to start Paper-only monitoring.")
    run_worker(interval_seconds=args.interval, once=args.once)


if __name__ == "__main__":
    main()
