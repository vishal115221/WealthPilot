import pytest

from risk_manager.trailing_stop import calculate_trailing_stop


def test_atr_trailing_stop_tightens_but_never_loosens():
    result = calculate_trailing_stop(
        entry_price=100, current_price=110, current_stop=95, atr=3,
        atr_multiple=2, profit_lock_trigger_atr=10,
    )
    assert result["stop_price"] == 104
    assert result["changed"] is True
    assert result["reason"] == "ATR_TRAIL"


def test_profit_lock_can_move_stop_above_entry_after_threshold():
    result = calculate_trailing_stop(
        entry_price=100, current_price=112, current_stop=105, atr=4,
        atr_multiple=2, profit_lock_trigger_atr=2, profit_lock_fraction=0.5,
    )
    assert result["stop_price"] == 106
    assert result["changed"] is True
    assert "PROFIT_LOCK" in result["reason"]


def test_stop_never_moves_down_when_price_falls():
    result = calculate_trailing_stop(
        entry_price=100, current_price=103, current_stop=98, atr=4,
        atr_multiple=2,
    )
    assert result["stop_price"] == 98
    assert result["changed"] is False


def test_already_touched_stop_is_reported_without_moving_it():
    result = calculate_trailing_stop(
        entry_price=100, current_price=94, current_stop=95, atr=2,
    )
    assert result["triggered"] is True
    assert result["stop_price"] == 95
    assert result["changed"] is False


@pytest.mark.parametrize("kwargs", [
    {"entry_price": 0},
    {"current_price": float("nan")},
    {"atr": -1},
    {"atr_multiple": 0},
    {"profit_lock_fraction": 1.1},
])
def test_invalid_trailing_stop_inputs_are_rejected(kwargs):
    values = {
        "entry_price": 100, "current_price": 110, "current_stop": 95,
        "atr": 2, "atr_multiple": 2, "profit_lock_trigger_atr": 1.5,
        "profit_lock_fraction": 0.5,
    }
    values.update(kwargs)
    with pytest.raises(ValueError):
        calculate_trailing_stop(**values)


def test_stop_is_rounded_to_paise():
    result = calculate_trailing_stop(
        entry_price=100, current_price=111.13, current_stop=95,
        atr=2.51, atr_multiple=2,
    )
    assert round(result["stop_price"], 2) == result["stop_price"]


def test_profit_locked_stop_can_trail_again_on_later_price_update():
    first = calculate_trailing_stop(
        entry_price=100, current_price=112, current_stop=95, atr=4,
        atr_multiple=2, profit_lock_trigger_atr=2, profit_lock_fraction=0.5,
    )
    second = calculate_trailing_stop(
        entry_price=100, current_price=116, current_stop=first["stop_price"],
        atr=4, atr_multiple=2, profit_lock_trigger_atr=2,
        profit_lock_fraction=0.5,
    )
    assert first["stop_price"] == 106
    assert second["stop_price"] >= first["stop_price"]


def test_break_even_stop_is_valid_after_profit_lock():
    result = calculate_trailing_stop(
        entry_price=100, current_price=110, current_stop=100, atr=2,
        atr_multiple=2, profit_lock_trigger_atr=2,
    )
    assert result["stop_price"] >= 100
    assert result["changed"] is True
