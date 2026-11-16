from datetime import datetime, timezone

import pytest

from data.live_market_store import (
    get_live_market_health,
    get_recent_live_ticks,
    initialize_live_market_store,
    save_live_ticks,
    update_stream_status,
)


def test_saves_and_reads_live_ticks_without_losing_volume_fields(tmp_path):
    db = tmp_path / "market.db"
    initialize_live_market_store(db)
    count = save_live_ticks([{
        "instrument_token": 738561,
        "last_price": 1335.8,
        "volume_traded": 3023138,
        "last_traded_quantity": 2,
        "average_traded_price": 1341.44,
        "oi": 0,
        "exchange_timestamp": datetime(2026, 11, 16, 11, 19, 44, tzinfo=timezone.utc),
    }], db)
    assert count == 1
    rows = get_recent_live_ticks(db_path=db)
    assert len(rows) == 1
    assert rows[0]["instrument_token"] == 738561
    assert rows[0]["volume_traded"] == 3023138
    assert rows[0]["last_traded_quantity"] == 2
    assert rows[0]["exchange_timestamp_ist"] == "2026-11-16T16:49:44+05:30"
    assert rows[0]["received_at_ist"].endswith("+05:30")


def test_empty_tick_batch_is_a_noop(tmp_path):
    db = tmp_path / "market.db"
    assert save_live_ticks([], db) == 0


def test_rejects_invalid_instrument_token(tmp_path):
    with pytest.raises(ValueError, match="instrument_token"):
        save_live_ticks([{"instrument_token": 0}], tmp_path / "market.db")


def test_stream_health_tracks_tick_count_and_status(tmp_path):
    db = tmp_path / "market.db"
    save_live_ticks([{"instrument_token": 123, "last_price": 10}], db)
    health = get_live_market_health(db)
    assert health["status"] == "RUNNING"
    assert health["ticks_received"] == 1
    update_stream_status("STOPPED", db_path=db)
    assert get_live_market_health(db)["status"] == "STOPPED"



def test_stream_health_preserves_error_when_stopped(tmp_path):
    db = tmp_path / "market.db"
    update_stream_status("ERROR", error="1006: peer dropped", db_path=db)
    update_stream_status("STOPPED", db_path=db)
    health = get_live_market_health(db)
    assert health["status"] == "STOPPED"
    assert health["last_error"] == "1006: peer dropped"


def test_successful_reconnect_can_clear_previous_error(tmp_path):
    db = tmp_path / "market.db"
    update_stream_status("ERROR", error="1006: peer dropped", db_path=db)
    update_stream_status("RUNNING", clear_error=True, db_path=db)
    health = get_live_market_health(db)
    assert health["status"] == "RUNNING"
    assert health["last_error"] is None



def test_naive_exchange_timestamp_is_treated_as_ist(tmp_path):
    db = tmp_path / "market.db"
    save_live_ticks([{
        "instrument_token": 123,
        "last_price": 100,
        "exchange_timestamp": datetime(2026, 11, 16, 9, 20, 0),
    }], db)
    row = get_recent_live_ticks(db_path=db)[0]
    assert row["exchange_timestamp_ist"] == "2026-11-16T09:20:00+05:30"


def test_health_exposes_ist_display_timestamps(tmp_path):
    db = tmp_path / "market.db"
    update_stream_status("RUNNING", db_path=db)
    health = get_live_market_health(db)
    assert health["updated_at_ist"].endswith("+05:30")
    assert health["started_at_ist"].endswith("+05:30")
