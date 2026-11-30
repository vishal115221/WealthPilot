from datetime import date, datetime, timedelta, timezone

import pytest

from paper_trading.derivative_execution import execute_derivative_paper_order
from paper_trading.derivative_ledger import (
    get_derivative_kill_switch,
    initialize_derivative_ledger,
)
from paper_trading.derivative_performance import (
    capture_derivative_daily_baseline,
    mark_derivative_position,
    update_derivative_daily_pnl_from_marks,
)
from paper_trading.instrument_models import PaperInstrument


NOW = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def allow_engine_unit_tests(monkeypatch):
    monkeypatch.setattr(
        "paper_trading.derivative_execution.require_capabilities",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "paper_trading.derivative_execution.get_operating_mode",
        lambda **kwargs: "MANUAL",
    )


def option():
    return PaperInstrument(
        "NIFTY26DEC25000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="CALL",
    )


def open_option(db):
    initialize_derivative_ledger(500000, db)
    execute_derivative_paper_order(
        option(), side="BUY", lots=1,
        quote={"bid": "99.95", "ask": "100.00", "timestamp": NOW.isoformat()},
        now=NOW, stop_price=90, fee_rate=0, db_path=db,
    )


def test_daily_derivative_pnl_uses_fresh_marked_option_value(tmp_path):
    db = tmp_path / "derivative.db"
    open_option(db)
    mark_derivative_position(
        option(), mark_price=100, quote_timestamp=NOW.isoformat(),
        now=NOW, db_path=db,
    )
    baseline = capture_derivative_daily_baseline(
        trading_day="2026-11-23", now=NOW, db_path=db,
    )
    assert baseline["opening_equity"] == 500000

    later = NOW + timedelta(minutes=5)
    mark_derivative_position(
        option(), mark_price=80, quote_timestamp=later.isoformat(),
        now=later, db_path=db,
    )
    result = update_derivative_daily_pnl_from_marks(
        trading_day="2026-11-23", now=later, loss_limit=1000,
        db_path=db,
    )
    assert result["current_equity"] == 498700
    assert result["daily_pnl"] == -1300
    assert result["breached"] is True
    assert get_derivative_kill_switch(db)["entries_halted"] is True


def test_daily_pnl_fails_closed_when_position_mark_is_missing(tmp_path):
    db = tmp_path / "derivative.db"
    open_option(db)
    with pytest.raises(ValueError, match="unmarked"):
        capture_derivative_daily_baseline(
            trading_day="2026-11-23", now=NOW, db_path=db,
        )


def test_daily_pnl_fails_closed_when_mark_is_stale(tmp_path):
    db = tmp_path / "derivative.db"
    open_option(db)
    mark_derivative_position(
        option(), mark_price=100, quote_timestamp=NOW.isoformat(),
        now=NOW, db_path=db,
    )
    capture_derivative_daily_baseline(
        trading_day="2026-11-23", now=NOW, db_path=db,
    )
    later = NOW + timedelta(minutes=1)
    with pytest.raises(ValueError, match="stale"):
        update_derivative_daily_pnl_from_marks(
            trading_day="2026-11-23", now=later, loss_limit=1000,
            db_path=db, max_mark_age_seconds=10,
        )


def test_daily_pnl_requires_baseline_and_matching_trading_date(tmp_path):
    db = tmp_path / "derivative.db"
    initialize_derivative_ledger(500000, db)
    with pytest.raises(RuntimeError, match="baseline"):
        update_derivative_daily_pnl_from_marks(
            trading_day="2026-11-23", now=NOW, loss_limit=1000,
            db_path=db,
        )
    with pytest.raises(ValueError, match="same local calendar date"):
        capture_derivative_daily_baseline(
            trading_day="2026-11-22", now=NOW, db_path=db,
        )
