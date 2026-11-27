from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scanner.cash_worker import run_cash_scan_cycle

IST = ZoneInfo("Asia/Kolkata")


def test_cash_worker_runs_both_horizons_and_only_prepares_pending_proposals(tmp_path, monkeypatch):
    import trading_modes.runtime_settings as runtime

    monkeypatch.setattr(runtime, "get_operating_mode", lambda: "SEMI_AUTOMATED")
    now = datetime(2026, 11, 24, 10, 0, tzinfo=IST)
    calls = []
    daily = {
        "trading_day": "2026-11-24",
        "baseline_at": "2026-11-24T03:45:00+00:00",
        "realized_pnl": 0.0,
        "daily_mark_to_market_pnl": 0.0,
        "updated_at": "2026-11-24T04:30:00+00:00",
    }

    def scanner(instruments, *, horizon, capability_db_path=None):
        calls.append(("scan", horizon))
        return {
            "horizon": horizon, "candidate_count": 1,
            "research_only": True, "execution_performed": False,
            "candidates": [],
        }

    def proposals(scan, **kwargs):
        calls.append(("proposal", scan["horizon"]))
        assert kwargs["preview_context"]["daily_pnl"] == daily
        return {"created_count": 0, "execution_performed": False}

    result = run_cash_scan_cycle(
        now=now, paper_db_path=tmp_path / "paper.db",
        approval_db_path=tmp_path / "approval.db",
        instrument_loader=lambda: [object()],
        risk_snapshot_provider=lambda **kwargs: (daily, object()),
        scanner_runner=scanner, proposal_runner=proposals,
    )

    assert calls == [
        ("scan", "INTRADAY"), ("proposal", "INTRADAY"),
        ("scan", "SWING"), ("proposal", "SWING"),
    ]
    assert result["status"] == "COMPLETED"
    assert result["approval_required"] is True
    assert result["execution_performed"] is False
    assert result["broker_orders_placed"] == 0


def test_cash_worker_blocks_outside_market_session():
    called = []
    result = run_cash_scan_cycle(
        now=datetime(2026, 11, 24, 16, 0, tzinfo=IST),
        scanner_runner=lambda *args, **kwargs: called.append(True),
    )
    assert result["status"] == "OUTSIDE_MARKET_SESSION"
    assert called == []


def test_cash_worker_blocks_without_semi_automated_mode(tmp_path, monkeypatch):
    import trading_modes.runtime_settings as runtime

    monkeypatch.setattr(runtime, "get_operating_mode", lambda: "MANUAL")
    result = run_cash_scan_cycle(
        now=datetime(2026, 11, 24, 10, 0, tzinfo=IST),
        paper_db_path=tmp_path / "paper.db",
    )
    assert result["status"] == "SEMI_AUTOMATED_MODE_REQUIRED"
    assert result["runs"] == []


def test_cash_worker_blocks_stale_daily_risk_snapshot(tmp_path, monkeypatch):
    import trading_modes.runtime_settings as runtime

    monkeypatch.setattr(runtime, "get_operating_mode", lambda: "SEMI_AUTOMATED")
    result = run_cash_scan_cycle(
        now=datetime(2026, 11, 24, 10, 0, tzinfo=IST),
        paper_db_path=tmp_path / "paper.db",
        risk_snapshot_provider=lambda **kwargs: (
            {"trading_day": "2026-11-23"}, object()
        ),
    )
    assert result["status"] == "RISK_SNAPSHOT_UNAVAILABLE"
    assert result["runs"] == []
