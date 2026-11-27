from datetime import datetime, timezone

import pytest

from paper_trading.trade_preview import build_paper_trade_preview
from config.capabilities import set_capability_enabled


NOW = datetime(2026, 11, 16, 5, 0, tzinfo=timezone.utc)  # 10:30 IST
SETUP = {
    "setup_status": "ELIGIBLE_FOR_PAPER_RISK_REVIEW",
    "entry_reference": 100.0,
    "stop_loss": 98.0,
    "target_1": 103.0,
    "target_2": 105.0,
}
ACCOUNT = {"available_cash": 50000.0}
DAILY = {
    "trading_day": "2026-11-16",
    "baseline_at": "2026-11-16 03:45:00",
    "realized_pnl": 0.0,
    "daily_mark_to_market_pnl": 0.0,
    "updated_at": "2026-11-16 04:59:00",
}
SAFETY = {"entries_halted": False}


def preview(**overrides):
    values = {
        "setup": SETUP,
        "symbol": "INFY",
        "account": ACCOUNT,
        "positions": [],
        "daily_pnl": DAILY,
        "safety": SAFETY,
        "now": NOW,
    }
    values.update(overrides)
    return build_paper_trade_preview(**values)


def test_builds_read_only_preview_with_central_risk_approval():
    result = preview()
    assert result["preview_status"] == "READY_FOR_EXPLICIT_PAPER_APPROVAL"
    assert result["quantity"] == 125
    assert result["estimated_stop_risk"] == 250
    assert result["required_cash"] < result["available_cash"]
    assert result["trading_mode"] == "PAPER"
    assert result["research_only"] is True


def test_blocks_non_eligible_scanner_setup():
    result = preview(setup={**SETUP, "setup_status": "NOT_ELIGIBLE_ALIGNMENT"})
    assert result["preview_status"] == "BLOCKED"


def test_blocks_when_kill_switch_is_active():
    result = preview(safety={"entries_halted": True})
    assert result["preview_status"] == "BLOCKED"
    assert "kill switch" in result["reason"].lower()


def test_blocks_missing_daily_baseline():
    result = preview(daily_pnl={**DAILY, "baseline_at": None})
    assert result["preview_status"] == "BLOCKED"


def test_blocks_stale_daily_pnl_snapshot():
    result = preview(daily_pnl={**DAILY, "updated_at": "2026-11-16 04:55:00"})
    assert result["preview_status"] == "BLOCKED"
    assert "stale" in result["reason"].lower()


def test_blocks_unknown_stop_on_existing_position():
    result = preview(positions=[{"symbol": "TCS", "exchange": "NSE", "stop_price": None}])
    assert result["preview_status"] == "BLOCKED"


def test_blocks_when_max_concurrent_positions_reached():
    positions = [
        {"symbol": symbol, "exchange": "NSE", "stop_price": 90.0}
        for symbol in ("TCS", "RELIANCE", "HDFCBANK")
    ]
    result = preview(positions=positions)
    assert result["preview_status"] == "BLOCKED"
    assert "Maximum concurrent positions" in result["reason"]


def test_blocks_missing_account_or_invalid_inputs():
    assert preview(account=None)["preview_status"] == "BLOCKED"
    assert preview(setup={**SETUP, "stop_loss": 100})["preview_status"] == "BLOCKED"



@pytest.mark.parametrize(
    ("strategy", "capability_id"),
    [("SWING", "strategy.swing"), ("INTRADAY", "strategy.intraday")],
)
def test_preview_blocks_when_selected_strategy_capability_is_disabled(
    tmp_path, strategy, capability_id
):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled(capability_id, False, db_path=capability_db)

    result = preview(strategy=strategy, capability_db_path=capability_db)

    assert result["preview_status"] == "BLOCKED"
    assert "disabled" in result["reason"].lower()



def test_intraday_preview_is_not_blocked_by_disabled_swing(tmp_path):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.swing", False, db_path=capability_db)

    result = preview(strategy="INTRADAY", capability_db_path=capability_db)

    assert result["preview_status"] == "READY_FOR_EXPLICIT_PAPER_APPROVAL"
    assert result["strategy"] == "INTRADAY"


def test_swing_preview_is_not_blocked_by_disabled_intraday(tmp_path):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=capability_db)

    result = preview(strategy="SWING", capability_db_path=capability_db)

    assert result["preview_status"] == "READY_FOR_EXPLICIT_PAPER_APPROVAL"
    assert result["strategy"] == "SWING"


def test_preview_rejects_unknown_strategy():
    result = preview(strategy="OPTIONS")
    assert result["preview_status"] == "BLOCKED"
    assert "INTRADAY or SWING" in result["reason"]



@pytest.mark.parametrize("capability_id", ["trading.paper", "segment.nse_cash"])
def test_preview_blocks_when_paper_or_cash_segment_is_disabled(
    tmp_path, capability_id
):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled(capability_id, False, db_path=capability_db)

    result = preview(strategy="INTRADAY", capability_db_path=capability_db)

    assert result["preview_status"] == "BLOCKED"
    assert "disabled" in result["reason"].lower()

def test_blocks_cash_preview_when_shared_cash_and_fno_positions_reach_limit():
    derivative_positions = [
        {"contract_key": f"NFO:CONTRACT{i}", "quantity": 65}
        for i in range(3)
    ]
    result = preview(derivative_positions=derivative_positions)
    assert result["preview_status"] == "BLOCKED"
    assert "Maximum concurrent positions" in result["reason"]


def test_cash_preview_counts_cash_and_fno_positions_together():
    cash_positions = [
        {"symbol": "TCS", "exchange": "NSE", "stop_price": 90.0}
    ]
    derivative_positions = [
        {"contract_key": "NFO:CONTRACT1", "quantity": 65},
        {"contract_key": "NFO:CONTRACT2", "quantity": 65},
    ]
    result = preview(
        positions=cash_positions,
        derivative_positions=derivative_positions,
    )
    assert result["preview_status"] == "BLOCKED"
    assert "Maximum concurrent positions" in result["reason"]
