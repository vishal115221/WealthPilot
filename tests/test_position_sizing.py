import pytest
from risk_manager.position_sizing import calculate_quantity


def test_position_size_respects_risk_and_cash_limits():
    qty = calculate_quantity(capital=50_000, entry_price=100, stop_price=95, risk_fraction=0.005)
    assert qty == 50


def test_invalid_long_stop_is_rejected():
    with pytest.raises(ValueError):
        calculate_quantity(capital=50_000, entry_price=100, stop_price=101)
