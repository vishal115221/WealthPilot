
from datetime import datetime, timedelta, timezone

from brokers.zerodha.monitoring import get_freshness_status


def test_missing_snapshot_returns_no_data():
    result = get_freshness_status(None)

    assert result["status"] == "NO DATA"
    assert result["age_seconds"] is None


def test_recent_positions_snapshot_is_fresh():
    now = datetime.now(timezone.utc)

    snapshot = {
        "dataset": "positions",
        "last_good_at": (now - timedelta(seconds=8)).isoformat(),
    }

    result = get_freshness_status(snapshot, now)

    assert result["status"] == "FRESH"


def test_positions_snapshot_can_be_delayed():
    now = datetime.now(timezone.utc)

    snapshot = {
        "dataset": "positions",
        "last_good_at": (now - timedelta(seconds=20)).isoformat(),
    }

    result = get_freshness_status(snapshot, now)

    assert result["status"] == "DELAYED"


def test_old_positions_snapshot_is_stale():
    now = datetime.now(timezone.utc)

    snapshot = {
        "dataset": "positions",
        "last_good_at": (now - timedelta(seconds=31)).isoformat(),
    }

    result = get_freshness_status(snapshot, now)

    assert result["status"] == "STALE"


def test_holdings_uses_its_own_polling_interval():
    now = datetime.now(timezone.utc)

    snapshot = {
        "dataset": "holdings",
        "last_good_at": (now - timedelta(seconds=90)).isoformat(),
    }

    result = get_freshness_status(snapshot, now)

    assert result["status"] == "FRESH"
