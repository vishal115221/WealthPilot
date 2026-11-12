
import pytest

from risk_manager.risk_controls import validate_paper_trade


def test_valid_trade_is_approved():
    result = validate_paper_trade(
        capital=50_000,
        entry_price=100,
        stop_price=95,
        quantity=50,
    )

    assert result["approved"] is True
    assert result["quantity"] == 50
    assert result["estimated_trade_risk"] == 250


def test_quantity_above_risk_limit_is_rejected():
    with pytest.raises(ValueError, match="exceeds risk limit"):
        validate_paper_trade(
            capital=50_000,
            entry_price=100,
            stop_price=95,
            quantity=51,
        )


def test_maximum_concurrent_positions_is_enforced():
    with pytest.raises(ValueError, match="Maximum concurrent"):
        validate_paper_trade(
            capital=50_000,
            entry_price=100,
            stop_price=95,
            quantity=10,
            open_positions_count=3,
        )


def test_daily_loss_limit_is_enforced():
    with pytest.raises(ValueError, match="daily loss limit"):
        validate_paper_trade(
            capital=50_000,
            entry_price=100,
            stop_price=95,
            quantity=10,
            daily_pnl=-500,
        )


def test_new_trade_cannot_exceed_remaining_daily_loss_budget():
    with pytest.raises(ValueError, match="remaining daily loss"):
        validate_paper_trade(
            capital=50_000,
            entry_price=100,
            stop_price=95,
            quantity=30,
            daily_pnl=-400,
        )


def test_fractional_quantity_is_rejected():
    with pytest.raises(ValueError, match="whole number"):
        validate_paper_trade(
            capital=50_000,
            entry_price=100,
            stop_price=95,
            quantity=1.5,
        )


def test_stop_above_entry_is_rejected():
    with pytest.raises(ValueError, match="below entry"):
        validate_paper_trade(
            capital=50_000,
            entry_price=100,
            stop_price=105,
            quantity=10,
        )


def test_zero_capital_is_rejected():
    with pytest.raises(ValueError, match="Capital must be positive"):
        validate_paper_trade(
            capital=0,
            entry_price=100,
            stop_price=95,
            quantity=10,
        )
