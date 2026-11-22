import pytest

from paper_trading.derivative_ledger import (
    get_derivative_daily_risk,
    get_derivative_kill_switch,
    initialize_derivative_ledger,
    set_derivative_kill_switch,
    update_derivative_daily_loss,
)


def test_daily_loss_below_limit_does_not_halt_entries(tmp_path):
    db = tmp_path / "risk.db"
    initialize_derivative_ledger(100000, db)
    result = update_derivative_daily_loss(
        trading_day="2026-11-23", daily_pnl=-500,
        loss_limit=1000, db_path=db,
    )
    assert result["breached"] is False
    assert result["kill_switch"]["entries_halted"] is False
    assert get_derivative_daily_risk("2026-11-23", db)["daily_pnl"] == -500


def test_daily_loss_at_limit_halts_new_entries(tmp_path):
    db = tmp_path / "risk.db"
    initialize_derivative_ledger(100000, db)
    result = update_derivative_daily_loss(
        trading_day="2026-11-23", daily_pnl=-1000,
        loss_limit=1000, db_path=db,
    )
    assert result["breached"] is True
    assert result["kill_switch"]["entries_halted"] is True
    assert "Daily loss limit breached" in result["kill_switch"]["reason"]


def test_manual_kill_switch_remains_separate_and_persistent(tmp_path):
    db = tmp_path / "risk.db"
    initialize_derivative_ledger(100000, db)
    set_derivative_kill_switch(True, "manual pause", db)
    update_derivative_daily_loss(
        trading_day="2026-11-23", daily_pnl=-100,
        loss_limit=1000, db_path=db,
    )
    state = get_derivative_kill_switch(db)
    assert state["entries_halted"] is True
    assert state["reason"] == "manual pause"


@pytest.mark.parametrize("day", ["not-a-date", "", None])
def test_daily_risk_rejects_invalid_trading_day(tmp_path, day):
    db = tmp_path / "risk.db"
    initialize_derivative_ledger(100000, db)
    with pytest.raises(ValueError, match="ISO date"):
        update_derivative_daily_loss(
            trading_day=day, daily_pnl=-100,
            loss_limit=1000, db_path=db,
        )


@pytest.mark.parametrize("limit", [0, -1, "NaN", "Infinity"])
def test_daily_risk_rejects_invalid_loss_limit(tmp_path, limit):
    db = tmp_path / "risk.db"
    initialize_derivative_ledger(100000, db)
    with pytest.raises(ValueError):
        update_derivative_daily_loss(
            trading_day="2026-11-23", daily_pnl=-100,
            loss_limit=limit, db_path=db,
        )


def test_daily_risk_can_update_same_day_snapshot_without_duplicate_rows(tmp_path):
    db = tmp_path / "risk.db"
    initialize_derivative_ledger(100000, db)
    update_derivative_daily_loss(
        trading_day="2026-11-23", daily_pnl=-300,
        loss_limit=1000, db_path=db,
    )
    update_derivative_daily_loss(
        trading_day="2026-11-23", daily_pnl=-1100,
        loss_limit=1000, db_path=db,
    )
    assert get_derivative_daily_risk("2026-11-23", db)["daily_pnl"] == -1100
    assert get_derivative_kill_switch(db)["entries_halted"] is True
