import pytest

from risk_manager.engine import evaluate_paper_trade


def test_central_engine_approves_valid_paper_equity_trade():
    result = evaluate_paper_trade(
        capital=50_000,
        entry_price=100,
        stop_price=95,
        quantity=50,
        daily_pnl=0,
        open_positions_count=0,
    )

    assert result["approved"] is True
    assert result["quantity"] == 50
    assert result["estimated_trade_risk"] == 250
    assert result["risk_engine"] == "CENTRAL"
    assert result["asset_class"] == "CASH_EQUITY"
    assert result["trading_mode"] == "PAPER"


def test_central_engine_rejects_trade_that_exceeds_daily_loss_budget():
    with pytest.raises(ValueError, match="remaining daily loss"):
        evaluate_paper_trade(
            capital=50_000,
            entry_price=100,
            stop_price=95,
            quantity=30,
            daily_pnl=-400,
        )


def test_central_engine_rejects_non_finite_inputs():
    with pytest.raises(ValueError, match="finite"):
        evaluate_paper_trade(
            capital=50_000,
            entry_price=float("nan"),
            stop_price=95,
            quantity=1,
        )


def test_central_engine_rejects_invalid_position_count():
    with pytest.raises(ValueError, match="non-negative integer"):
        evaluate_paper_trade(
            capital=50_000,
            entry_price=100,
            stop_price=95,
            quantity=1,
            open_positions_count=-1,
        )
