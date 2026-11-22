import pytest

from scanner.strategy_preferences import (
    enabled_strategy_ids,
    list_strategy_preferences,
    set_strategy_enabled,
)


def test_strategy_preferences_seed_all_individual_rules_enabled(tmp_path):
    rows = list_strategy_preferences(db_path=tmp_path / "strategies.db")
    assert len(rows) == 12
    assert all(item["enabled"] for item in rows)


def test_disable_one_strategy_preserves_other_strategies(tmp_path):
    db = tmp_path / "strategies.db"
    set_strategy_enabled("swing.breakout", False, db_path=db)
    enabled = enabled_strategy_ids("SWING", db_path=db)
    assert "swing.breakout" not in enabled
    assert "swing.trend_following" in enabled


def test_strategy_preference_persists_and_records_actor(tmp_path):
    db = tmp_path / "strategies.db"
    updated = set_strategy_enabled("intraday.vwap_breakout", False, actor="tester", db_path=db)
    assert updated["enabled"] is False
    assert updated["updated_by"] == "tester"
    assert next(
        item for item in list_strategy_preferences(db_path=db)
        if item["strategy_id"] == "intraday.vwap_breakout"
    )["enabled"] is False


def test_enabling_strategy_requires_parent_capability(tmp_path):
    strategy_db = tmp_path / "strategies.db"
    capability_db = tmp_path / "capabilities.db"
    from config.capabilities import set_capability_enabled

    set_capability_enabled("strategy.swing", False, db_path=capability_db)
    with pytest.raises(RuntimeError):
        set_strategy_enabled(
            "swing.breakout", True, db_path=strategy_db,
            capability_db_path=capability_db,
        )


def test_empty_enabled_set_does_not_silently_enable_all(tmp_path):
    db = tmp_path / "strategies.db"
    for item in list_strategy_preferences(db_path=db, horizon="SWING"):
        set_strategy_enabled(item["strategy_id"], False, db_path=db)
    assert enabled_strategy_ids("SWING", db_path=db) == ()
