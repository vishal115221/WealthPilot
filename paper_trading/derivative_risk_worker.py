"""Unattended Paper-only F&O mark, exit and daily-risk cycle.

This worker only reads Zerodha quotes and writes to the local derivative Paper
ledger. It never submits broker orders. Start explicitly with --enable.
"""
from __future__ import annotations

import argparse
import os
import time
from datetime import datetime, time as clock_time
from zoneinfo import ZoneInfo

from paper_trading.ledger import DEFAULT_DB_PATH, _connect

IST = ZoneInfo("Asia/Kolkata")
MAX_QUOTE_AGE_SECONDS = 10


def _positions(db_path):
    with _connect(db_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_derivative_positions'"
        ).fetchone()
    if not exists:
        return []
    from paper_trading.derivative_ledger import get_derivative_positions
    return get_derivative_positions(db_path)


def _quotes(client, positions):
    keys = sorted({
        f'{row["exchange"]}:{row["symbol"]}' for row in positions
    })
    if not keys:
        return {}
    raw = client.quote(keys)
    result = {}
    for row in positions:
        key = f'{row["exchange"]}:{row["symbol"]}'
        q = raw.get(key) if isinstance(raw, dict) else None
        if not isinstance(q, dict):
            continue
        depth = q.get("depth") or {}
        buys, sells = depth.get("buy") or [], depth.get("sell") or []
        stamp = q.get("timestamp")
        if not buys or not sells or stamp is None:
            continue
        if isinstance(stamp, datetime):
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=IST)
            stamp = stamp.isoformat()
        else:
            stamp = str(stamp)
            try:
                parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            except ValueError:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=IST)
            stamp = parsed.isoformat()
        result[row["contract_key"]] = {
            "bid": buys[0].get("price"),
            "ask": sells[0].get("price"),
            "timestamp": stamp,
        }
    return result


def _instrument(row):
    from datetime import date
    from decimal import Decimal
    from paper_trading.instrument_models import PaperInstrument
    return PaperInstrument(
        symbol=row["symbol"], exchange=row["exchange"],
        kind=row["instrument_kind"], strategy=row["strategy"],
        lot_size=int(row["lot_size"]), tick_size=Decimal("0.05"),
        underlying=row["underlying"], expiry=date.fromisoformat(row["expiry"]),
        strike=Decimal(str(row["strike"])) if row["strike"] is not None else None,
        option_right=row["option_right"],
        holding_style=row.get("holding_style", "SWING"),
    )


def _halt_entries_for_risk_failure(db_path, reason):
    from paper_trading.derivative_ledger import set_derivative_kill_switch
    set_derivative_kill_switch(True, reason[:250], db_path=db_path)


def run_derivative_risk_cycle(*, db_path=DEFAULT_DB_PATH, now=None, client=None,
                              daily_loss_limit=None, max_quote_age_seconds=MAX_QUOTE_AGE_SECONDS):
    """Refresh every open contract, process long-position exits and update daily risk.

    The opening baseline is captured only during the first 15 minutes of the
    regular NSE session. If the worker misses that window, it fails closed
    rather than treating an arbitrary intraday equity value as opening equity.
    """
    current = datetime.now(IST) if now is None else now
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware.")
    current = current.astimezone(IST)
    day = current.date().isoformat()
    positions = _positions(db_path)
    if positions:
        if client is None:
            from brokers.zerodha.client import get_authenticated_client
            client = get_authenticated_client()
        quotes = _quotes(client, positions)
    else:
        quotes = {}

    from paper_trading.derivative_performance import (
        capture_derivative_daily_baseline, mark_derivative_position,
        update_derivative_daily_pnl_from_marks,
    )
    from paper_trading.derivative_execution import execute_derivative_paper_order

    marked, closed, failed, exit_jobs = [], [], [], []
    for row in positions:
        key = row["contract_key"]
        quote = quotes.get(key)
        if quote is None:
            failed.append({"contract_key": key, "reason": "Missing timestamped two-sided quote"})
            continue
        try:
            instrument = _instrument(row)
            bid = instrument.validate_price(quote["bid"])
            ask = instrument.validate_price(quote["ask"])
            if ask < bid:
                raise ValueError("Ask is below bid.")
            # Long positions are liquidated at bid; use executable price for equity and triggers.
            mark = bid
            mark_derivative_position(
                instrument, mark_price=mark, quote_timestamp=quote["timestamp"],
                now=current, max_quote_age_seconds=max_quote_age_seconds, db_path=db_path,
            )
            marked.append(key)
            stop = row.get("stop_price_paise")
            target = row.get("target_price_paise")
            trigger = (
                "STOP_LOSS" if stop is not None and mark <= float(stop) / 100
                else "TARGET" if target is not None and mark >= float(target) / 100
                else None
            )
            if trigger:
                exit_jobs.append((row, instrument, quote, trigger))
        except Exception as exc:
            failed.append({"contract_key": key, "reason": f"{type(exc).__name__}: {str(exc)[:220]}"})

    # Do not create a daily risk snapshot from incomplete market marks.
    still_open = _positions(db_path)
    missing = [p["contract_key"] for p in still_open if p["contract_key"] not in marked]
    if missing:
        _halt_entries_for_risk_failure(
            db_path, "Derivative risk marks incomplete; refresh all open positions before re-enabling entries."
        )
        return {"status": "PARTIAL", "marked": len(marked), "closed": closed,
                "failed": failed, "unmarked_open_positions": missing,
                "daily_risk": None, "entries_must_remain_blocked": True,
                "paper_only": True, "broker_orders_placed": 0}

    if daily_loss_limit is None:
        account = None
        from paper_trading.derivative_ledger import get_derivative_account
        account = get_derivative_account(db_path)
        if account is None:
            raise RuntimeError("Derivative Paper account is not initialized.")
        from config.settings import settings
        daily_loss_limit = float(account["initial_capital"]) * float(settings.max_daily_loss)

    # Baseline is immutable per day. The first baseline must be established
    # close to the opening bell; later cycles only update the daily P&L.
    with _connect(db_path) as conn:
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_derivative_daily_baselines'"
        ).fetchone()
        baseline = conn.execute(
            "SELECT 1 FROM paper_derivative_daily_baselines WHERE trading_day=?", (day,)
        ).fetchone() if table else None
    if baseline is None:
        if current.time().replace(tzinfo=None) > clock_time(9, 30):
            _halt_entries_for_risk_failure(
                db_path, "Derivative opening-equity baseline missed; manual risk review required."
            )
            return {"status": "RISK_BASELINE_MISSING", "marked": len(marked),
                    "closed": closed, "failed": failed, "daily_risk": None,
                    "entries_must_remain_blocked": True, "paper_only": True,
                    "broker_orders_placed": 0}
        baseline_result = capture_derivative_daily_baseline(
            trading_day=day, now=current, db_path=db_path,
            max_mark_age_seconds=max_quote_age_seconds,
        )
    else:
        baseline_result = None
    # Capture opening equity before exits change cash or reserved margin.
    for row, instrument, quote, trigger in exit_jobs:
        try:
            execution = execute_derivative_paper_order(
                instrument, side="SELL", lots=int(row["lots"]), quote=quote,
                now=current, fee_rate=0.001, db_path=db_path,
                max_quote_age_seconds=max_quote_age_seconds,
            )
            closed.append({"contract_key": row["contract_key"],
                           "trigger": trigger, "execution": execution})
        except Exception as exc:
            failed.append({"contract_key": row["contract_key"],
                           "reason": f"{type(exc).__name__}: {str(exc)[:220]}"})
    if failed:
        _halt_entries_for_risk_failure(
            db_path, "One or more derivative monitoring/exit actions failed; manual risk review required."
        )
    try:
        risk = update_derivative_daily_pnl_from_marks(
            trading_day=day, now=current, loss_limit=daily_loss_limit,
            db_path=db_path, max_mark_age_seconds=max_quote_age_seconds,
        )
    except Exception:
        _halt_entries_for_risk_failure(
            db_path, "Derivative daily-risk calculation failed; manual risk review required."
        )
        raise
    return {"status": "COMPLETED", "marked": len(marked), "closed": closed,
            "failed": failed, "baseline": baseline_result, "daily_risk": risk,
            "entries_must_remain_blocked": bool(risk.get("breached")) or bool(failed),
            "paper_only": True, "broker_orders_placed": 0}


def run_worker(*, db_path=DEFAULT_DB_PATH, interval_seconds=15, once=False):
    if not isinstance(interval_seconds, int) or not 10 <= interval_seconds <= 300:
        raise ValueError("interval_seconds must be from 10 to 300.")
    # The main monitor invokes this cycle itself. Share its lock so an
    # operator cannot accidentally run a second risk loop against the same DB.
    from paper_trading.monitor_worker import _ProcessLock
    lock_path = f"{db_path}.monitor.lock"
    with _ProcessLock(lock_path):
        while True:
            try:
                result = run_derivative_risk_cycle(db_path=db_path)
                print(f"[{datetime.now(IST).isoformat()}] {result['status']} "
                      f"marked={result['marked']} closed={len(result['closed'])} "
                      f"failed={len(result['failed'])}")
            except Exception as exc:
                # A failed risk cycle is not a permission to trade; the proposal
                # pipeline independently requires a fresh persisted risk snapshot.
                print(f"[{datetime.now(IST).isoformat()}] RISK CYCLE FAILED: {type(exc).__name__}: {exc}")
            if once:
                return
            time.sleep(interval_seconds)


def main():
    parser = argparse.ArgumentParser(description="WealthPilot Paper-only derivative risk worker")
    parser.add_argument("--enable", action="store_true", help="Explicitly enable unattended Paper F&O monitoring.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=15)
    args = parser.parse_args()
    if not args.enable:
        parser.error("F&O risk worker is OFF by default; pass --enable explicitly.")
    run_worker(interval_seconds=args.interval, once=args.once)


if __name__ == "__main__":
    main()
