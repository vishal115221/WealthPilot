import pytest

from config.capabilities import (
    CAPABILITIES,
    initialize_registry,
    list_capabilities,
    set_capability_enabled,
    require_capability,
    CapabilityDisabledError,
    CapabilityNotReadyError,
)


def test_registry_seeds_safe_defaults(tmp_path):
    rows = list_capabilities(tmp_path / "capabilities.db")
    by_id = {item["id"]: item for item in rows}

    assert by_id["market.india"]["enabled"] is True
    assert by_id["segment.nse_cash"]["enabled"] is True
    assert by_id["trading.paper"]["enabled"] is True
    assert by_id["trading.live"]["enabled"] is False
    assert by_id["segment.nfo_options"]["enabled"] is False
    assert by_id["market.us"]["enabled"] is False


def test_user_can_disable_and_reenable_ready_feature(tmp_path):
    db = tmp_path / "capabilities.db"
    disabled = set_capability_enabled(
        "strategy.swing", False, db_path=db
    )
    assert disabled["enabled"] is False

    enabled = set_capability_enabled(
        "strategy.swing", True, db_path=db
    )
    assert enabled["enabled"] is True


@pytest.mark.parametrize("capability_id", [
    "trading.live",
    "segment.nfo_futures",
    "segment.nfo_options",
    "strategy.futures",
    "strategy.options",
    "exchange.bse",
    "exchange.mcx",
    "market.us",
])
def test_unready_capabilities_cannot_be_enabled(tmp_path, capability_id):
    with pytest.raises(RuntimeError, match="requires"):
        set_capability_enabled(
            capability_id, True, db_path=tmp_path / "capabilities.db"
        )


def test_unknown_capability_is_rejected(tmp_path):
    with pytest.raises(KeyError):
        set_capability_enabled(
            "market.unknown", True, db_path=tmp_path / "capabilities.db"
        )


def test_registry_initialization_preserves_user_preferences(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.swing", False, db_path=db)
    initialize_registry(db)
    row = next(
        item for item in list_capabilities(db)
        if item["id"] == "strategy.swing"
    )
    assert row["enabled"] is False


def test_every_declared_capability_has_a_stable_id():
    ids = [item["id"] for item in CAPABILITIES]
    assert len(ids) == len(set(ids))



def test_runtime_guard_blocks_disabled_strategy(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.swing", False, db_path=db)
    with pytest.raises(CapabilityDisabledError, match="disabled"):
        require_capability("strategy.swing", db_path=db)


def test_runtime_guard_blocks_child_when_parent_market_disabled(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("market.india", False, db_path=db)
    with pytest.raises(CapabilityDisabledError, match="market.india"):
        require_capability("strategy.intraday", db_path=db)


def test_runtime_guard_blocks_unready_capability(tmp_path):
    db = tmp_path / "capabilities.db"
    with pytest.raises(CapabilityNotReadyError, match="requires"):
        require_capability("trading.live", db_path=db)


def test_runtime_guard_allows_enabled_strategy_and_dependencies(tmp_path):
    db = tmp_path / "capabilities.db"
    capability = require_capability("strategy.intraday", db_path=db)
    assert capability["enabled"] is True
    assert capability["ready"] is True
