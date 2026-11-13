
from brokers.zerodha.snapshot_store import (
    initialize_database,
    save_success,
    save_failure,
    get_snapshot,
    get_all_snapshots,
    get_archived_live_orders,
    get_archived_live_trades,
)


def test_successful_snapshot_can_be_saved_and_read(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    save_success("positions", {"net": [{"symbol": "INFY"}]}, db_path)
    result = get_snapshot("positions", db_path)

    assert result["status"] == "OK"
    assert result["payload"]["net"][0]["symbol"] == "INFY"
    assert result["fetched_at"] is not None
    assert result["last_good_at"] is not None


def test_failure_does_not_overwrite_last_good_snapshot(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    original_payload = {"net": [{"symbol": "TCS"}]}
    save_success("positions", original_payload, db_path)

    save_failure("positions", "Temporary API error", db_path)
    result = get_snapshot("positions", db_path)

    assert result["status"] == "ERROR"
    assert result["payload"] == original_payload
    assert result["error_message"] == "Temporary API error"
    assert result["consecutive_failures"] == 1
    assert result["last_good_at"] is not None


def test_consecutive_failures_are_counted(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    save_failure("orders", "Timeout", db_path)
    save_failure("orders", "Timeout again", db_path)

    result = get_snapshot("orders", db_path)

    assert result["consecutive_failures"] == 2

def test_all_snapshots_can_be_retrieved(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    save_success("positions", {"net": []}, db_path)
    save_success("orders", [], db_path)

    results = get_all_snapshots(db_path)

    assert set(results.keys()) == {"positions", "orders"}
    assert results["positions"]["payload"] == {"net": []}
    assert results["orders"]["payload"] == []

def test_initialize_database_creates_archive_tables_idempotently(tmp_path):
    import sqlite3

    db_path = tmp_path / "fresh.db"
    initialize_database(db_path)
    initialize_database(db_path)

    with sqlite3.connect(db_path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }

    assert {"account_snapshots", "live_orders", "live_trades", "worker_health"} <= tables


def test_archived_history_getters_initialize_missing_tables(tmp_path):
    db_path = tmp_path / "legacy.db"

    assert get_archived_live_orders(db_path) == []
    assert get_archived_live_trades(db_path) == []
