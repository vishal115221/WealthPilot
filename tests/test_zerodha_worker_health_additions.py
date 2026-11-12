from brokers.zerodha.snapshot_store import (
    get_worker_health,
    initialize_database,
    start_worker_health,
    update_worker_health,
)


def test_worker_started_at_is_preserved_during_one_run(tmp_path):
    db_path = tmp_path / "health.db"
    initialize_database(db_path)
    start_worker_health(db_path)
    first = get_worker_health(db_path)
    update_worker_health("RUNNING", db_path=db_path)
    second = get_worker_health(db_path)
    assert second["started_at"] == first["started_at"]


def test_new_worker_run_resets_started_at_and_run_health(tmp_path):
    db_path = tmp_path / "health.db"
    initialize_database(db_path)
    start_worker_health(db_path)
    first = get_worker_health(db_path)
    update_worker_health(
        "ERROR", last_error="temporary error", db_path=db_path
    )
    start_worker_health(db_path)
    second = get_worker_health(db_path)
    assert second["status"] == "RUNNING"
    assert second["last_error"] is None
    assert second["consecutive_failures"] == 0
    assert second["last_cycle_at"] is None
    assert second["started_at"] >= first["started_at"]


def test_stopping_worker_preserves_failure_diagnostics(tmp_path):
    db_path = tmp_path / "health.db"
    initialize_database(db_path)
    update_worker_health("ERROR", last_error="API failure", db_path=db_path)
    before = get_worker_health(db_path)
    update_worker_health("STOPPED", db_path=db_path)
    after = get_worker_health(db_path)
    assert after["status"] == "STOPPED"
    assert after["last_error"] == before["last_error"]
    assert after["consecutive_failures"] == before["consecutive_failures"]
