
from brokers.zerodha.sync_worker import (
    SYNC_SCHEDULE,
    run_sync_cycle,
)
from brokers.zerodha.snapshot_store import (
    initialize_database,
    save_success,
    get_snapshot,
)


class FakeKiteClient:
    def positions(self):
        return {"net": [{"tradingsymbol": "INFY"}], "day": []}

    def orders(self):
        return [{"order_id": "ORDER123", "status": "COMPLETE"}]

    def trades(self):
        return [{"trade_id": "TRADE123"}]

    def margins(self):
        return {"equity": {"available": {"live_balance": 10000}}}

    def holdings(self):
        return [{"tradingsymbol": "TCS", "quantity": 2}]

    def profile(self):
        return {"user_name": "Test User"}


class PartiallyFailingClient(FakeKiteClient):
    def orders(self):
        raise RuntimeError("Temporary API error")


def test_sync_cycle_saves_requested_datasets(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    result = run_sync_cycle(
        FakeKiteClient(),
        db_path,
        datasets=["positions", "orders"],
    )

    assert result == {"positions": "OK", "orders": "OK"}
    assert get_snapshot("positions", db_path)["status"] == "OK"
    assert get_snapshot("orders", db_path)["status"] == "OK"
    assert get_snapshot("trades", db_path) is None


def test_one_endpoint_failure_does_not_stop_other_datasets(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    result = run_sync_cycle(
        PartiallyFailingClient(),
        db_path,
        datasets=["positions", "orders", "trades"],
    )

    assert result["positions"] == "OK"
    assert result["orders"] == "ERROR"
    assert result["trades"] == "OK"


def test_failed_sync_preserves_previous_snapshot(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    save_success("orders", [{"order_id": "OLD"}], db_path)

    run_sync_cycle(
        PartiallyFailingClient(),
        db_path,
        datasets=["orders"],
    )

    result = get_snapshot("orders", db_path)

    assert result["status"] == "ERROR"
    assert result["payload"] == [{"order_id": "OLD"}]


def test_sync_schedule_has_expected_intervals():
    assert SYNC_SCHEDULE["positions"][1] == 5
    assert SYNC_SCHEDULE["orders"][1] == 5
    assert SYNC_SCHEDULE["trades"][1] == 5
    assert SYNC_SCHEDULE["margins"][1] == 30
    assert SYNC_SCHEDULE["holdings"][1] == 60
    assert SYNC_SCHEDULE["profile"][1] == 900

class FakeRateLimitError(Exception):
    status_code = 429


class RateLimitedClient(FakeKiteClient):
    def positions(self):
        raise FakeRateLimitError("Too many requests")


def test_rate_limit_skips_remaining_datasets(tmp_path):
    db_path = tmp_path / "test.db"
    initialize_database(db_path)

    result = run_sync_cycle(
        RateLimitedClient(),
        db_path,
        datasets=["positions", "orders", "trades"],
    )

    assert result["positions"] == "ERROR"
    assert result["rate_limited"] is True
    assert result["orders"] == "SKIPPED"
    assert result["trades"] == "SKIPPED"

    assert get_snapshot("orders", db_path) is None
    assert get_snapshot("trades", db_path) is None