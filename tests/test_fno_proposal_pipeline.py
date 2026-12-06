from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from config.capabilities import initialize_registry
from instruments.models import AssetClass, Instrument, InstrumentType, Market, OptionType
from paper_trading.derivative_ledger import (
    initialize_derivative_ledger,
    get_derivative_daily_risk,
    set_derivative_kill_switch,
    update_derivative_daily_loss,
)
from scanner.fno_proposal_pipeline import create_option_proposals_from_scan
from trading_modes.derivative_trade_approval import list_derivative_trade_proposals


def _instrument(today, *, underlying="ABC", symbol=None):
    symbol = symbol or f"{underlying}26DEC100CE"
    return Instrument(
        instrument_id=f"TEST:{underlying}_OPTION",
        symbol=symbol,
        market=Market.INDIA,
        exchange="NFO",
        segment="STOCK_OPTIONS",
        asset_class=AssetClass.EQUITY,
        instrument_type=InstrumentType.OPTION,
        currency="INR",
        timezone="Asia/Kolkata",
        tick_size=Decimal("0.05"),
        lot_size=25,
        expiry=today + timedelta(days=30),
        strike=Decimal("100"),
        option_type=OptionType.CALL,
        underlying_symbol=underlying,
        provider_symbol=symbol,
        provider_token="123",
    )


def _setup(tmp_path):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    today = now.astimezone(__import__("zoneinfo").ZoneInfo("Asia/Kolkata")).date()
    ledger = tmp_path / "derivatives.db"
    approvals = tmp_path / "approvals.db"
    capabilities = tmp_path / "capabilities.db"
    initialize_derivative_ledger(500_000, ledger)
    initialize_registry(capabilities)
    update_derivative_daily_loss(
        trading_day=today.isoformat(), daily_pnl=0,
        loss_limit=5_000, db_path=ledger,
    )
    daily_risk = get_derivative_daily_risk(today.isoformat(), ledger)
    contract = _instrument(today)
    stamp = now.isoformat()
    scan = {
        "research_only": True,
        "horizon": "SWING",
        "data_source": "Zerodha Kite; NSE underlying + NFO contract data",
        "results": [{
            "status": "RESEARCH_CANDIDATE",
            "underlying": "ABC",
            "recommendation": "BUY CALL",
            "contract_symbol": contract.provider_symbol,
            "option_contract": contract,
            "quote_timestamp": stamp,
            "option_type": "CALL",
            "expiry": contract.expiry.isoformat(),
            "strike": 100,
            "lot_size": 25,
            "entry_premium": 10,
            "bid": 9.95,
            "ask": 10.05,
            "premium_stop_loss": 8,
            "premium_target": 14,
            "premium_candle_timestamp": stamp,
            "reason": "Bullish trend and momentum alignment",
        }],
    }
    return now, today, ledger, approvals, capabilities, daily_risk, scan


def test_option_scan_creates_deduplicated_pending_approval(tmp_path):
    now, _, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    kwargs = {
        "now": now, "daily_risk": daily_risk,
        "approval_db_path": approvals, "derivative_db_path": ledger,
        "capability_db_path": capabilities,
    }
    first = create_option_proposals_from_scan(scan, **kwargs)
    second = create_option_proposals_from_scan(scan, **kwargs)

    assert first["created_count"] == 1
    assert second["created_count"] == 1
    assert first["created"][0]["proposal_id"] == second["created"][0]["proposal_id"]
    assert first["created"][0]["state"] == "PENDING"
    assert first["execution_performed"] is False
    rows = list_derivative_trade_proposals(db_path=approvals)
    assert len(rows) == 1
    proposal = rows[0]["proposal"]
    assert proposal["instrument_kind"] == "OPTION"
    assert proposal["lots"] > 0
    assert proposal["stop_price"] == "8"
    assert proposal["target_price"] == "14"
    assert proposal["research_only"] is True


def test_active_proposals_reserve_position_capacity_within_same_scan(tmp_path):
    from paper_trading.derivative_ledger import configure_derivative_risk_limits

    now, today, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    configure_derivative_risk_limits(max_open_positions=1, db_path=ledger)
    second_contract = _instrument(today, underlying="XYZ")
    second = dict(scan["results"][0])
    second.update({
        "underlying": "XYZ",
        "contract_symbol": second_contract.provider_symbol,
        "option_contract": second_contract,
    })
    scan["results"].append(second)

    result = create_option_proposals_from_scan(
        scan, now=now, daily_risk=daily_risk,
        approval_db_path=approvals, derivative_db_path=ledger,
        capability_db_path=capabilities,
    )

    assert result["created_count"] == 1
    assert result["created"][0]["state"] == "PENDING"
    assert len(result["skipped"]) == 1
    assert "including active proposals" in result["skipped"][0]["reason"]
    assert len(list_derivative_trade_proposals(db_path=approvals)) == 1


def test_active_proposals_reserve_estimated_premium_cash_within_same_scan(tmp_path):
    now, today, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    first = scan["results"][0]
    first.update({
        "entry_premium": 100,
        "bid": 99.5,
        "ask": 100.5,
        "premium_stop_loss": 99.9,
        "premium_target": 110,
    })
    second_contract = _instrument(today, underlying="XYZ")
    second = dict(first)
    second.update({
        "underlying": "XYZ",
        "contract_symbol": second_contract.provider_symbol,
        "option_contract": second_contract,
        "entry_premium": 10,
        "bid": 9.95,
        "ask": 10.05,
        "premium_stop_loss": 8,
        "premium_target": 14,
    })
    scan["results"] = [first, second]

    result = create_option_proposals_from_scan(
        scan, now=now, daily_risk=daily_risk,
        approval_db_path=approvals, derivative_db_path=ledger,
        capability_db_path=capabilities,
    )

    assert result["created_count"] == 2
    proposals = list_derivative_trade_proposals(db_path=approvals)
    by_symbol = {item["proposal"]["symbol"]: item["proposal"] for item in proposals}
    assert by_symbol[first["contract_symbol"]]["lots"] == 199
    assert by_symbol[second["contract_symbol"]]["lots"] == 8
    assert by_symbol[first["contract_symbol"]]["estimated_entry_price"] == "100"
    assert by_symbol[second["contract_symbol"]]["estimated_entry_price"] == "10"


def test_active_proposal_cash_reservation_persists_across_scans(tmp_path):
    now, today, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    first = scan["results"][0]
    first.update({
        "entry_premium": 100,
        "bid": 99.5,
        "ask": 100.5,
        "premium_stop_loss": 99.9,
        "premium_target": 110,
    })
    first_result = create_option_proposals_from_scan(
        scan, now=now, daily_risk=daily_risk,
        approval_db_path=approvals, derivative_db_path=ledger,
        capability_db_path=capabilities,
    )
    assert first_result["created_count"] == 1

    second_contract = _instrument(today, underlying="XYZ")
    second = dict(first)
    second.update({
        "underlying": "XYZ",
        "contract_symbol": second_contract.provider_symbol,
        "option_contract": second_contract,
        "entry_premium": 10,
        "bid": 9.95,
        "ask": 10.05,
        "premium_stop_loss": 8,
        "premium_target": 14,
    })
    scan["results"] = [second]
    second_result = create_option_proposals_from_scan(
        scan, now=now, daily_risk=daily_risk,
        approval_db_path=approvals, derivative_db_path=ledger,
        capability_db_path=capabilities,
    )

    assert second_result["created_count"] == 1
    saved = {
        item["proposal"]["symbol"]: item["proposal"]
        for item in list_derivative_trade_proposals(db_path=approvals)
    }
    assert saved[second_contract.provider_symbol]["lots"] == 8


def test_existing_active_proposal_is_reused_without_second_reservation(tmp_path):
    now, _, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    kwargs = {
        "now": now, "daily_risk": daily_risk,
        "approval_db_path": approvals, "derivative_db_path": ledger,
        "capability_db_path": capabilities,
    }
    first = create_option_proposals_from_scan(scan, **kwargs)
    second = create_option_proposals_from_scan(scan, **kwargs)

    assert first["created"][0]["proposal_id"] == second["created"][0]["proposal_id"]
    assert second["created"][0]["reused"] is True
    assert len(list_derivative_trade_proposals(db_path=approvals)) == 1


def test_option_proposal_fails_closed_for_stale_quote(tmp_path):
    now, _, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    scan["results"][0]["quote_timestamp"] = (now - timedelta(seconds=30)).isoformat()
    result = create_option_proposals_from_scan(
        scan, now=now, daily_risk=daily_risk,
        approval_db_path=approvals, derivative_db_path=ledger,
        capability_db_path=capabilities,
    )
    assert result["created_count"] == 0
    assert "stale" in result["skipped"][0]["reason"].lower()
    assert list_derivative_trade_proposals(db_path=approvals) == []


def test_option_proposal_requires_persisted_current_daily_risk(tmp_path):
    now, _, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    forged = dict(daily_risk, daily_pnl=123.45)
    with pytest.raises(ValueError, match="persisted Paper ledger"):
        create_option_proposals_from_scan(
            scan, now=now, daily_risk=forged,
            approval_db_path=approvals, derivative_db_path=ledger,
            capability_db_path=capabilities,
        )
    with pytest.raises(ValueError, match="stale or future-dated"):
        create_option_proposals_from_scan(
            scan, now=now + timedelta(seconds=180),
            daily_risk=daily_risk, approval_db_path=approvals,
            derivative_db_path=ledger, capability_db_path=capabilities,
        )


def test_option_proposal_obeys_derivative_kill_switch(tmp_path):
    now, _, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    set_derivative_kill_switch(True, "test halt", db_path=ledger)
    with pytest.raises(RuntimeError, match="entries are halted"):
        create_option_proposals_from_scan(
            scan, now=now, daily_risk=daily_risk,
            approval_db_path=approvals, derivative_db_path=ledger,
            capability_db_path=capabilities,
        )
    assert list_derivative_trade_proposals(db_path=approvals) == []


def test_option_proposal_rejects_missing_quote_timestamp_and_wide_spread(tmp_path):
    now, _, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    scan["results"][0]["quote_timestamp"] = None
    result = create_option_proposals_from_scan(
        scan, now=now, daily_risk=daily_risk,
        approval_db_path=approvals, derivative_db_path=ledger,
        capability_db_path=capabilities,
    )
    assert result["created_count"] == 0
    assert "timestamp" in result["skipped"][0]["reason"].lower()

    scan["results"][0]["quote_timestamp"] = now.isoformat()
    scan["results"][0]["ask"] = 10.50
    result = create_option_proposals_from_scan(
        scan, now=now, daily_risk=daily_risk,
        approval_db_path=approvals, derivative_db_path=ledger,
        capability_db_path=capabilities,
    )
    assert result["created_count"] == 0
    assert "spread" in result["skipped"][0]["reason"].lower()


def test_futures_and_non_candidate_rows_never_create_proposals(tmp_path):
    now, _, ledger, approvals, capabilities, daily_risk, scan = _setup(tmp_path)
    scan["results"] = [
        {"status": "RESEARCH_CANDIDATE", "recommendation": "BUY FUTURE",
         "contract_symbol": "ABCFUT"},
        {"status": "NO_SETUP", "recommendation": "BUY CALL"},
    ]
    result = create_option_proposals_from_scan(
        scan, now=now, daily_risk=daily_risk,
        approval_db_path=approvals, derivative_db_path=ledger,
        capability_db_path=capabilities,
    )
    assert result["created_count"] == 0
    assert result["execution_performed"] is False
    assert list_derivative_trade_proposals(db_path=approvals) == []


def test_production_orchestrator_connects_scanner_output_to_pending_pipeline(monkeypatch):
    from scanner import fno_proposal_pipeline as pipeline

    captured = {}
    scan = {
        "horizon": "INTRADAY",
        "universe_count": 12,
        "setup_count": 3,
        "candidate_count": 1,
        "results": [],
        "errors": [{"underlying": "XYZ", "error": "test-only"}],
        "research_only": True,
    }
    proposals = {
        "created_count": 1,
        "created": [{"proposal_id": "a" * 64, "state": "PENDING"}],
        "skipped": [],
        "research_only": True,
        "execution_performed": False,
    }

    monkeypatch.setattr(
        "scanner.fno_scanner.scan_zerodha_fno_universe",
        lambda **kwargs: scan,
    )
    monkeypatch.setattr(
        pipeline,
        "create_option_proposals_from_scan",
        lambda result, **kwargs: captured.update(
            {"scan_result": result, "kwargs": kwargs}
        ) or proposals,
    )
    # The production orchestrator deliberately re-reads persisted daily risk
    # after the potentially long-running scan. Keep this orchestration test
    # isolated from the developer's real ledger and provide the fresh record.
    persisted_risk = {
        "trading_day": datetime.now(timezone.utc).date().isoformat(),
        "snapshot_at": datetime.now(timezone.utc).isoformat(),
    }
    monkeypatch.setattr(
        "paper_trading.derivative_ledger.get_derivative_daily_risk",
        lambda trading_day, db_path: persisted_risk
        if trading_day == persisted_risk["trading_day"] else None,
    )
    now = datetime.now(timezone.utc)
    result = pipeline.run_zerodha_fno_scan_to_approval_inbox(
        horizon="INTRADAY",
        now=now,
        daily_risk={"trading_day": now.date().isoformat()},
    )

    assert captured["scan_result"] is scan
    assert captured["kwargs"]["daily_risk"] is persisted_risk
    proposal_now = captured["kwargs"]["now"]
    assert isinstance(proposal_now, datetime)
    assert proposal_now.tzinfo is not None
    assert proposal_now >= now
    assert result["scan"]["universe_count"] == 12
    assert result["scan"]["error_count"] == 1
    assert result["proposals"]["created"][0]["state"] == "PENDING"
    assert result["approval_required"] is True
    assert result["execution_performed"] is False


def test_production_orchestrator_rejects_naive_timestamp():
    from scanner.fno_proposal_pipeline import run_zerodha_fno_scan_to_approval_inbox

    with pytest.raises(ValueError, match="timezone-aware"):
        run_zerodha_fno_scan_to_approval_inbox(
            now=datetime(2026, 11, 24, 10, 0),
            daily_risk={},
        )

def test_pipeline_lease_blocks_concurrent_runs_and_releases(tmp_path):
    from trading_modes.derivative_trade_approval import derivative_proposal_pipeline_lock

    db = tmp_path / "approvals.db"
    with derivative_proposal_pipeline_lock(db):
        with pytest.raises(RuntimeError, match="already in progress"):
            with derivative_proposal_pipeline_lock(db):
                pass

    # A completed run releases its lease, so the next run can acquire it.
    with derivative_proposal_pipeline_lock(db):
        pass


def test_pipeline_lease_recovers_after_expiry(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from trading_modes.derivative_trade_approval import derivative_proposal_pipeline_lock

    db = tmp_path / "approvals.db"
    with derivative_proposal_pipeline_lock(db):
        pass

    expired = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO derivative_pipeline_locks(lock_name,owner,expires_at) "
            "VALUES('fno_scan_to_approval_inbox','abandoned-owner',?)",
            (expired,),
        )

    with derivative_proposal_pipeline_lock(db):
        with sqlite3.connect(db) as conn:
            owner = conn.execute(
                "SELECT owner FROM derivative_pipeline_locks "
                "WHERE lock_name='fno_scan_to_approval_inbox'"
            ).fetchone()[0]
            assert owner != "abandoned-owner"

