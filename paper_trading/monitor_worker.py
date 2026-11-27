"""Opt-in unattended Paper trailing-stop monitor.

Reads Zerodha market data only. All executions are simulated in the local
Paper ledger; this module never submits broker orders.
Run explicitly with: python -m paper_trading.monitor_worker --enable
"""
import argparse
import time
from tempfile import TemporaryDirectory
from datetime import datetime, time as clock_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from paper_trading.ledger import (
    DEFAULT_DB_PATH,
    initialize_ledger,
    record_paper_risk_event,
    _connect,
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
    with _connect(db_path) as connection:
        audit_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_risk_audit'"
        ).fetchone()
    if audit_table is None:
        return
    record_paper_risk_event(
        event_type, "SYSTEM", "NSE", "WORKER", reason,
        details=details or {}, db_path=db_path,
    )



DERIVATIVE_SQUAREOFF_BUFFER_MINUTES = 5
DERIVATIVE_MAX_QUOTE_AGE_SECONDS = 10


def _derivative_positions_if_initialized(db_path):
    """Return derivative positions without creating or migrating derivative tables."""
    with _connect(db_path) as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='paper_derivative_positions'"
        ).fetchone()
    if exists is None:
        return []
    from paper_trading.derivative_ledger import get_derivative_positions
    return get_derivative_positions(db_path)




def _cash_positions_if_initialized(db_path):
    """Return cash positions without creating a cash account or ledger schema."""
    with _connect(db_path) as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_positions'"
        ).fetchone()
    if exists is None:
        return []
    return get_paper_positions(db_path)


def _kite_derivative_exit_quotes(client, positions):
    """Fetch one read-only NFO quote batch and extract timestamped top-of-book."""
    instruments = sorted({
        f'{str(row["exchange"]).upper()}:{str(row["symbol"]).upper()}'
        for row in positions
    })
    if not instruments:
        return {}
    response = client.quote(instruments)
    if not isinstance(response, dict):
        raise RuntimeError("Invalid NFO quote response from Zerodha.")
    quotes = {}
    for row in positions:
        instrument = f'{str(row["exchange"]).upper()}:{str(row["symbol"]).upper()}'
        raw = response.get(instrument)
        if not isinstance(raw, dict):
            continue
        depth = raw.get("depth") or {}
        buys = depth.get("buy") or []
        sells = depth.get("sell") or []
        if not buys or not sells:
            continue
        timestamp = raw.get("timestamp")
        if timestamp is None:
            continue
        if isinstance(timestamp, datetime):
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=IST)
            timestamp = timestamp.isoformat()
        else:
            timestamp = str(timestamp)
            try:
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            except ValueError:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=IST)
            timestamp = parsed.isoformat()
        quotes[row["contract_key"]] = {
            "bid": buys[0].get("price"),
            "ask": sells[0].get("price"),
            "timestamp": timestamp,
        }
    return quotes


def _run_derivative_squareoff_cycle(
    *, db_path, now, client=None,
    session_close_provider=None, quote_fetcher=None,
    buffer_minutes=DERIVATIVE_SQUAREOFF_BUFFER_MINUTES,
):
    """Attempt intraday derivative exits during the final five scheduled minutes."""
    if isinstance(buffer_minutes, bool) or not isinstance(buffer_minutes, int) or not 1 <= buffer_minutes <= 30:
        raise ValueError("Derivative square-off buffer must be an integer from 1 to 30 minutes.")
    positions = _derivative_positions_if_initialized(db_path)
    intraday = [
        row for row in positions
        if row.get("holding_style", "SWING") == "INTRADAY"
    ]
    if not intraday:
        return {"status": "IDLE", "closed": [], "failed": [], "positions": 0}

    from config.capabilities import require_capability
    try:
        require_capability("trading.paper")
    except Exception as exc:
        return {
            "status": "BLOCKED",
            "closed": [],
            "failed": [{"reason": f"Paper trading capability unavailable: {exc}"}],
            "positions": len(intraday),
        }

    if session_close_provider is None:
        from data.market_calendar import default_market_calendar
        session_close_provider = default_market_calendar.session_close_at
    close_at = session_close_provider("NFO", now.date())
    if close_at is None:
        return {
            "status": "NO_SESSION",
            "closed": [],
            "failed": [],
            "positions": len(intraday),
        }
    if close_at.tzinfo is None:
        raise ValueError("Market calendar session close must be timezone-aware.")
    close_at = close_at.astimezone(IST)
    squareoff_at = close_at - timedelta(minutes=buffer_minutes)
    if now < squareoff_at:
        return {
            "status": "NOT_DUE",
            "closed": [],
            "failed": [],
            "positions": len(intraday),
            "squareoff_at": squareoff_at.isoformat(),
        }
    if now >= close_at:
        return {
            "status": "WINDOW_CLOSED",
            "closed": [],
            "failed": [{
                "reason": "Pre-close quote window has passed; no post-close fill was fabricated."
            }],
            "positions": len(intraday),
        }

    # An injected quote fetcher is a complete test/runtime boundary: it
    # must not trigger an unrelated broker authentication lookup. Resolve a
    # live Kite client only when the real quote adapter is selected.
    if quote_fetcher is None:
        if client is None:
            from brokers.zerodha.client import get_authenticated_client
            client = get_authenticated_client()
        quote_fetcher = _kite_derivative_exit_quotes
    try:
        quotes = quote_fetcher(client, intraday)
    except Exception:
        # Missing quote snapshots are passed through as absent; the square-off
        # service records each contract as failed and leaves it open for retry.
        quotes = {}

    from paper_trading.derivative_squareoff import square_off_intraday_derivatives
    result = square_off_intraday_derivatives(
        now=now,
        session_close_at=squareoff_at,
        quotes_by_contract=quotes,
        db_path=db_path,
        max_quote_age_seconds=DERIVATIVE_MAX_QUOTE_AGE_SECONDS,
    )
    result["positions"] = len(intraday)
    result["squareoff_at"] = squareoff_at.isoformat()
    return result


def run_monitoring_cycle(*, db_path=DEFAULT_DB_PATH, now=None, client=None, atr_builder=None, derivative_session_close_provider=None, derivative_quote_fetcher=None, derivative_squareoff_buffer_minutes=DERIVATIVE_SQUAREOFF_BUFFER_MINUTES):
    """Run one fail-closed monitoring cycle; injectable client/time for tests."""
    if (isinstance(derivative_squareoff_buffer_minutes, bool)
            or not isinstance(derivative_squareoff_buffer_minutes, int)
            or not 1 <= derivative_squareoff_buffer_minutes <= 30):
        raise ValueError("Derivative square-off buffer must be an integer from 1 to 30 minutes.")

    current = datetime.now(IST) if now is None else now
    if current.tzinfo is None:
        current = current.replace(tzinfo=IST)
    current = current.astimezone(IST)

    # Refresh cash-equity marks before the combined portfolio risk snapshot.
    # Quote service validates NSE instrument, positive LTP and timestamp freshness.
    cash_positions_for_risk = _cash_positions_if_initialized(db_path)
    cash_mark_error = None
    if cash_positions_for_risk and _market_session_open(current):
        try:
            if client is None:
                from brokers.zerodha.client import get_authenticated_client
                client = get_authenticated_client()
            from data.zerodha_quote_service import fetch_paper_position_quotes
            from paper_trading.ledger import update_paper_position_market_marks
            cash_quotes = fetch_paper_position_quotes(
                client, cash_positions_for_risk, now=current
            )
            update_paper_position_market_marks(cash_quotes, db_path=db_path)
        except Exception as exc:
            cash_mark_error = f"{type(exc).__name__}: {str(exc)[:220]}"
            try:
                from paper_trading.ledger import set_paper_kill_switch
                set_paper_kill_switch(
                    True, "Combined portfolio risk blocked: cash marks unavailable.",
                    db_path=db_path,
                )
            except Exception:
                pass

    # Run derivative marks, stop/target checks and daily-risk updates as part
    # of the same opt-in monitor service. The shared cash account is authoritative;
    # activate the derivative cycle only after derivative position schema exists.
    derivative_risk_result = {"status": "IDLE", "marked": 0, "closed": [],
                              "failed": [], "broker_orders_placed": 0}
    with _connect(db_path) as connection:
        derivative_positions_schema_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_derivative_positions'"
        ).fetchone()
    if derivative_positions_schema_exists and cash_mark_error:
        derivative_risk_result = {
            "status": "BLOCKED_CASH_MARKS",
            "marked": 0, "closed": [], "failed": [{"reason": cash_mark_error}],
            "entries_must_remain_blocked": True, "broker_orders_placed": 0,
        }
    elif derivative_positions_schema_exists and _market_session_open(current):
        try:
            from paper_trading.derivative_risk_worker import run_derivative_risk_cycle
            derivative_risk_result = run_derivative_risk_cycle(
                db_path=db_path, now=current, client=client,
                max_quote_age_seconds=DERIVATIVE_MAX_QUOTE_AGE_SECONDS,
            )
        except Exception as exc:
            try:
                from paper_trading.derivative_ledger import set_derivative_kill_switch
                set_derivative_kill_switch(
                    True,
                    "Derivative risk worker failed; manual risk review required.",
                    db_path=db_path,
                )
            except Exception:
                pass
            derivative_risk_result = {
                "status": "ERROR", "marked": 0, "closed": [],
                "failed": [{"reason": f"{type(exc).__name__}: {str(exc)[:250]}"}],
                "entries_must_remain_blocked": True, "broker_orders_placed": 0,
            }

    try:
        derivative_result = _run_derivative_squareoff_cycle(
            db_path=db_path,
            now=current,
            client=client,
            session_close_provider=derivative_session_close_provider,
            quote_fetcher=derivative_quote_fetcher,
            buffer_minutes=derivative_squareoff_buffer_minutes,
        )
    except Exception as exc:
        # Derivative calendar/data failures must not suppress the independent
        # cash-equity monitoring path. No exit is attempted without validation.
        derivative_result = {
            "status": "ERROR",
            "closed": [],
            "failed": [{"reason": f"{type(exc).__name__}: {str(exc)[:250]}"}],
            "positions": 0,
        }
    if derivative_result["status"] not in {"IDLE", "NOT_DUE", "NO_SESSION"}:
        _audit("WORKER_HEARTBEAT", "DERIVATIVE_SQUAREOFF_" + derivative_result["status"], db_path, {
            "positions": derivative_result.get("positions", 0),
            "closed": len(derivative_result.get("closed", [])),
            "failed": len(derivative_result.get("failed", [])),
            "paper_only": True,
            "broker_orders_placed": 0,
        })

    positions = _cash_positions_if_initialized(db_path)
    if not positions:
        status = "IDLE" if derivative_result["status"] in {"IDLE", "NOT_DUE", "NO_SESSION"} else "DERIVATIVE_SQUAREOFF"
        if status == "IDLE":
            _audit("WORKER_HEARTBEAT", "NO_OPEN_POSITIONS", db_path)
        return {
            "status": status,
            "positions": 0,
            "derivative_squareoff": derivative_result,
            "derivative_risk": derivative_risk_result,
            "paper_only": True,
            "broker_orders_placed": 0,
        }

    if not _market_session_open(current):
        _audit("WORKER_HEARTBEAT", "MARKET_SESSION_CLOSED", db_path,
               {"open_positions": len(positions)})
        return {"status": "OUTSIDE_MARKET_HOURS", "positions": len(positions), "derivative_squareoff": derivative_result, "derivative_risk": derivative_risk_result, "paper_only": True, "broker_orders_placed": 0}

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
        "derivative_squareoff": derivative_result,
        "derivative_risk": derivative_risk_result,
    }



def run_live_data_self_test():
    """Validate live Zerodha quote + completed-candle ATR on a temporary ledger.

    This one-shot diagnostic never reads or writes the user's real Paper
    ledger and never submits broker orders.
    """
    current = datetime.now(IST)
    if not _market_session_open(current):
        raise RuntimeError(
            "Live-data self-test is available only Monday-Friday, 09:15-15:30 IST. "
            "No ledger was created or changed."
        )

    from brokers.zerodha.client import get_authenticated_client
    from data.zerodha_quote_service import fetch_paper_position_quotes
    from data.zerodha_trailing_atr import build_paper_position_atrs

    client = get_authenticated_client()
    seed_position = {"symbol": "INFY", "exchange": "NSE", "strategy": "INTRADAY"}
    atr_result = build_paper_position_atrs(client, [seed_position], now=current)
    atr = atr_result["atr_by_instrument"].get("NSE:INFY")
    if atr is None:
        reasons = "; ".join(item["reason"] for item in atr_result["skipped"])
        raise RuntimeError(
            "Could not calculate INFY ATR from completed 5-minute candles: "
            + (reasons or "ATR unavailable")
        )

    current = datetime.now(IST)
    quote = fetch_paper_position_quotes(client, [seed_position], now=current)["NSE:INFY"]
    market_price = float(quote["last_price"])
    entry_price = market_price - (4.0 * float(atr))
    initial_stop = entry_price - (2.0 * float(atr))
    if initial_stop <= 0 or entry_price <= 0:
        raise RuntimeError("INFY ATR is too large relative to its live price for a safe test setup.")
    if entry_price > 60_000:
        raise RuntimeError("Test position exceeds the isolated ₹60,000 test allocation.")

    with TemporaryDirectory(prefix="wealthpilot-live-data-test-") as folder:
        db_path = Path(folder) / "live_data_test.db"
        initialize_ledger(60_000, db_path)
        _execute_paper_order(
            "INFY", "NSE", "BUY", 1, entry_price,
            fee_rate=0, stop_price=initial_stop, strategy="INTRADAY",
            db_path=db_path,
        )
        cycle_now = datetime.now(IST)
        outcome = run_monitoring_cycle(
            db_path=db_path,
            now=cycle_now,
            client=client,
            atr_builder=lambda _client, _positions, now: {
                "atr_by_instrument": {"NSE:INFY": float(atr)},
                "skipped": [],
            },
        )
        positions = get_paper_positions(db_path)
        if outcome["status"] != "COMPLETED":
            raise RuntimeError("Live-data monitor cycle failed: " + outcome["status"])
        if outcome["broker_orders_placed"] != 0:
            raise RuntimeError("Safety check failed: broker order count was not zero.")
        if len(positions) != 1 or positions[0]["stop_price"] <= initial_stop:
            raise RuntimeError("Live quote/ATR cycle did not tighten the isolated Paper stop.")
        return {
            "status": "LIVE_DATA_SELF_TEST_PASSED",
            "instrument": "NSE:INFY",
            "quote_timestamp": quote["quote_timestamp"],
            "quote_age_seconds": round(quote["age_seconds"], 2),
            "market_price": market_price,
            "completed_candle_atr": float(atr),
            "initial_test_entry": round(entry_price, 2),
            "initial_stop": round(initial_stop, 2),
            "new_stop": positions[0]["stop_price"],
            "paper_ledger": "TEMPORARY_ONLY",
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


def run_worker(
    *, db_path=DEFAULT_DB_PATH, interval_seconds=DEFAULT_INTERVAL_SECONDS,
    once=False,
    derivative_squareoff_buffer_minutes=DERIVATIVE_SQUAREOFF_BUFFER_MINUTES,
):
    if not isinstance(interval_seconds, int) or not 10 <= interval_seconds <= 300:
        raise ValueError("Polling interval must be between 10 and 300 seconds.")
    if (isinstance(derivative_squareoff_buffer_minutes, bool)
            or not isinstance(derivative_squareoff_buffer_minutes, int)
            or not 1 <= derivative_squareoff_buffer_minutes <= 30):
        raise ValueError("Derivative square-off buffer must be an integer from 1 to 30 minutes.")
    lock_path = Path(db_path).with_suffix(Path(db_path).suffix + ".monitor.lock")
    with _ProcessLock(lock_path):
        _audit("WORKER_STARTED", "PAPER_MONITOR_STARTED", db_path, {
            "interval_seconds": interval_seconds, "once": once,
        })
        try:
            while True:
                try:
                    outcome = run_monitoring_cycle(
                        db_path=db_path,
                        derivative_squareoff_buffer_minutes=derivative_squareoff_buffer_minutes,
                    )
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
    parser.add_argument("--live-data-self-test", action="store_true",
                        help="Validate real Zerodha quote/ATR data in a temporary ledger during market hours.")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS,
                        help="Polling interval in seconds (10-300, default 30).")
    parser.add_argument("--derivative-squareoff-buffer-minutes", type=int,
                        default=DERIVATIVE_SQUAREOFF_BUFFER_MINUTES,
                        help="Attempt intraday derivative paper exits this many minutes before NFO close (1-30, default 5).")
    args = parser.parse_args()
    if args.self_test and args.live_data_self_test:
        parser.error("Choose only one self-test mode.")
    if args.self_test:
        print(run_offline_self_test())
        return
    if args.live_data_self_test:
        print(run_live_data_self_test())
        return
    if not args.enable:
        parser.error("Monitoring is OFF by default. Use --self-test or pass --enable to start Paper-only monitoring.")
    run_worker(
        interval_seconds=args.interval,
        once=args.once,
        derivative_squareoff_buffer_minutes=args.derivative_squareoff_buffer_minutes,
    )


if __name__ == "__main__":
    main()
