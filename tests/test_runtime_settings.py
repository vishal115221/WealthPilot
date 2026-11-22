import pytest

from trading_modes.runtime_settings import (
    get_operating_mode,
    set_operating_mode,
)


def test_runtime_mode_defaults_without_persisting(tmp_path):
    db_path = tmp_path / "runtime.db"
    assert get_operating_mode(default="MANUAL", db_path=db_path) == "MANUAL"
    assert get_operating_mode(default="SEMI_AUTOMATED", db_path=db_path) == "SEMI_AUTOMATED"


def test_runtime_mode_persists_across_reads(tmp_path):
    db_path = tmp_path / "runtime.db"
    assert set_operating_mode("SEMI_AUTOMATED", db_path=db_path) == "SEMI_AUTOMATED"
    assert get_operating_mode(default="MANUAL", db_path=db_path) == "SEMI_AUTOMATED"


def test_runtime_mode_can_switch_back_to_manual(tmp_path):
    db_path = tmp_path / "runtime.db"
    set_operating_mode("SEMI_AUTOMATED", db_path=db_path)
    assert set_operating_mode("MANUAL", db_path=db_path) == "MANUAL"
    assert get_operating_mode(db_path=db_path) == "MANUAL"


def test_fully_automated_mode_is_locked(tmp_path):
    with pytest.raises(ValueError, match="locked"):
        set_operating_mode("FULLY_AUTOMATED", db_path=tmp_path / "runtime.db")


@pytest.mark.parametrize("mode", ["AUTO", "", None, 123])
def test_invalid_runtime_modes_are_rejected(tmp_path, mode):
    with pytest.raises(ValueError):
        set_operating_mode(mode, db_path=tmp_path / "runtime.db")
