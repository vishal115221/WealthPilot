from datetime import datetime
from zoneinfo import ZoneInfo

from paper_trading.derivative_ledger import (
    initialize_derivative_ledger,
    update_derivative_daily_loss,
)
from scanner.fno_worker import run_fno_scan_cycle

IST = ZoneInfo("Asia/Kolkata")


def test_fno_worker_runs_both_horizons_and_never_executes(tmp_path, monkeypatch):
    import trading_modes.runtime_settings as runtime
    monkeypatch.setattr(runtime, "get_operating_mode", lambda: "SEMI_AUTOMATED")
    db = tmp_path / "derivative.db"
    initialize_derivative_ledger(500000, db)
    update_derivative_daily_loss(
        trading_day="2026-11-24", daily_pnl=0, loss_limit=5000, db_path=db,
    )
    calls = []

    def fake_runner(**kwargs):
        calls.append(kwargs["horizon"])
        return {"proposals": {"created_count": 0}, "execution_performed": False}

    result = run_fno_scan_cycle(
        now=datetime(2026, 11, 24, 10, 0, tzinfo=IST),
        derivative_db_path=db,
        scanner_runner=fake_runner,
    )

    assert calls == ["INTRADAY", "SWING"]
    assert result["status"] == "COMPLETED"
    assert result["approval_required"] is True
    assert result["execution_performed"] is False
    assert result["broker_orders_placed"] == 0


def test_fno_worker_blocks_when_daily_risk_snapshot_is_missing(tmp_path, monkeypatch):
    import trading_modes.runtime_settings as runtime
    monkeypatch.setattr(runtime, "get_operating_mode", lambda: "SEMI_AUTOMATED")
    db = tmp_path / "derivative.db"
    initialize_derivative_ledger(500000, db)
    called = []

    result = run_fno_scan_cycle(
        now=datetime(2026, 11, 24, 10, 0, tzinfo=IST),
        derivative_db_path=db,
        scanner_runner=lambda **kwargs: called.append(kwargs),
    )

    assert result["status"] == "RISK_SNAPSHOT_UNAVAILABLE_OR_BREACHED"
    assert called == []


def test_fno_worker_does_not_scan_outside_market_hours(monkeypatch):
    called = []
    result = run_fno_scan_cycle(
        now=datetime(2026, 11, 24, 16, 0, tzinfo=IST),
        scanner_runner=lambda **kwargs: called.append(kwargs),
    )
    assert result["status"] == "OUTSIDE_MARKET_SESSION"
    assert called == []


def test_fno_worker_blocks_proposal_generation_in_manual_mode(tmp_path, monkeypatch):
    import trading_modes.runtime_settings as runtime

    monkeypatch.setattr(runtime, "get_operating_mode", lambda: "MANUAL")
    called = []
    result = run_fno_scan_cycle(
        now=datetime(2026, 11, 24, 10, 0, tzinfo=IST),
        derivative_db_path=tmp_path / "derivative.db",
        scanner_runner=lambda **kwargs: called.append(kwargs),
    )

    assert result["status"] == "SEMI_AUTOMATED_MODE_REQUIRED"
    assert result["runs"] == []
    assert result["execution_performed"] is False
    assert result["broker_orders_placed"] == 0
    assert called == []
