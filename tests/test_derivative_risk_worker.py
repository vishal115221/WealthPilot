from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from paper_trading.derivative_ledger import (
    get_derivative_daily_risk,
    get_derivative_kill_switch,
    initialize_derivative_ledger,
)
from paper_trading.derivative_risk_worker import run_derivative_risk_cycle

IST = ZoneInfo("Asia/Kolkata")


def test_daily_risk_worker_captures_baseline_and_pnl_without_open_positions(tmp_path):
    db = tmp_path / "derivative.db"
    initialize_derivative_ledger(500000, db)
    now = datetime(2026, 11, 24, 9, 20, tzinfo=IST)

    result = run_derivative_risk_cycle(db_path=db, now=now)

    assert result["status"] == "COMPLETED"
    assert result["baseline"]["opening_equity"] == 500000
    assert result["daily_risk"]["daily_pnl"] == 0
    assert result["daily_risk"]["breached"] is False
    assert result["paper_only"] is True
    assert result["broker_orders_placed"] == 0
    assert get_derivative_daily_risk("2026-11-24", db)["breached"] is False


def test_daily_risk_worker_fails_closed_if_first_baseline_is_missed(tmp_path):
    db = tmp_path / "derivative.db"
    initialize_derivative_ledger(500000, db)
    now = datetime(2026, 11, 24, 9, 31, tzinfo=IST)

    result = run_derivative_risk_cycle(db_path=db, now=now)

    assert result["status"] == "RISK_BASELINE_MISSING"
    assert result["entries_must_remain_blocked"] is True
    assert get_derivative_daily_risk("2026-11-24", db) is None
    assert get_derivative_kill_switch(db)["entries_halted"] is True
