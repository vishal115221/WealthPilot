import sqlite3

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
    assert by_id["research.backtesting"]["enabled"] is True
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



def test_listing_exposes_effective_state_and_dependency_reason(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("market.india", False, db_path=db)
    rows = {item["id"]: item for item in list_capabilities(db)}

    assert rows["strategy.intraday"]["enabled"] is True
    assert rows["strategy.intraday"]["effective_enabled"] is False
    assert rows["strategy.intraday"]["dependencies"][0]["id"] == "market.india"
    assert "India market" in rows["strategy.intraday"]["effective_blocked_reason"]


def test_opportunity_report_depends_on_ai_assistant(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("ai.assistant", False, db_path=db)
    with pytest.raises(CapabilityDisabledError, match="ai.assistant"):
        require_capability("ai.opportunity_reports", db_path=db)



def test_registry_persists_explicit_schema_version(tmp_path):
    db = tmp_path / "capabilities.db"
    initialize_registry(db)

    with sqlite3.connect(db) as connection:
        row = connection.execute(
            "SELECT schema_version FROM capability_schema_meta WHERE id=1"
        ).fetchone()

    assert row == (1,)


def test_registry_rejects_database_from_newer_schema(tmp_path):
    db = tmp_path / "capabilities.db"
    initialize_registry(db)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE capability_schema_meta SET schema_version=999 WHERE id=1"
        )

    with pytest.raises(RuntimeError, match="newer than this WealthPilot build"):
        list_capabilities(db)



def test_opportunity_reports_depend_on_intraday_strategy(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=db)
    rows = {item["id"]: item for item in list_capabilities(db)}

    assert rows["ai.opportunity_reports"]["effective_enabled"] is False
    assert "Intraday scanner" in rows["ai.opportunity_reports"]["effective_blocked_reason"]
    with pytest.raises(CapabilityDisabledError, match="strategy.intraday"):
        require_capability("ai.opportunity_reports", db_path=db)



def test_transitive_dependency_blocks_opportunity_reports_when_market_is_disabled(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("market.india", False, db_path=db)

    rows = {item["id"]: item for item in list_capabilities(db)}
    assert rows["ai.opportunity_reports"]["effective_enabled"] is False
    assert "India market" in rows["ai.opportunity_reports"]["effective_blocked_reason"]

    with pytest.raises(CapabilityDisabledError, match="market.india"):
        require_capability("ai.opportunity_reports", db_path=db)


def test_dependency_cycle_fails_closed(tmp_path, monkeypatch):
    import config.capabilities as capability_module

    monkeypatch.setitem(
        capability_module._CAPABILITY_DEPENDENCIES,
        "strategy.swing",
        ("strategy.intraday",),
    )
    monkeypatch.setitem(
        capability_module._CAPABILITY_DEPENDENCIES,
        "strategy.intraday",
        ("strategy.swing",),
    )

    with pytest.raises(CapabilityNotReadyError, match="cycle"):
        require_capability("strategy.swing", db_path=tmp_path / "capabilities.db")
