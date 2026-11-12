
from brokers.zerodha.snapshot_store import (
    initialize_database,
    update_worker_health,
    get_worker_health,
)


def test_worker_health_can_be_created(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    update_worker_health("RUNNING", db_path=db_path)
    result = get_worker_health(db_path)

    assert result["status"] == "RUNNING"
    assert result["started_at"] is not None
    assert result["consecutive_failures"] == 0


def test_worker_failure_is_recorded(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    update_worker_health(
        "ERROR",
        last_error="Temporary connection failure",
        db_path=db_path,
    )

    result = get_worker_health(db_path)

    assert result["status"] == "ERROR"
    assert result["last_error"] == "Temporary connection failure"
    assert result["consecutive_failures"] == 1


def test_worker_success_resets_failure_count(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    update_worker_health(
        "ERROR",
        last_error="Temporary failure",
        db_path=db_path,
    )

    update_worker_health(
        "RUNNING",
        db_path=db_path,
    )

    result = get_worker_health(db_path)

    assert result["status"] == "RUNNING"
    assert result["consecutive_failures"] == 0
    assert result["last_error"] is None

def test_worker_started_at_is_preserved(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    update_worker_health("RUNNING", db_path=db_path)
    first = get_worker_health(db_path)

    update_worker_health("RUNNING", db_path=db_path)
    second = get_worker_health(db_path)

    assert second["started_at"] == first["started_at"]