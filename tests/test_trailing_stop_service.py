from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from paper_trading.execution import _execute_paper_order, get_paper_positions
from paper_trading.ledger import initialize_ledger
from paper_trading.trailing_stop_service import update_paper_trailing_stops


IST = ZoneInfo("Asia/Kolkata")


class FakeKiteClient:
    def __init__(self, response):
        self.response = response
        self.requested = None

    def quote(self, instruments):
        self.requested = instruments
        return self.response


def quote(price, timestamp="2026-11-13 10:00:00"):
    return {"last_price": price, "timestamp": timestamp}


def make_db(tmp_path, symbol="INFY", strategy="INTRADAY"):
    path = tmp_path / "paper.db"
    initialize_ledger(50_000, path)
    _execute_paper_order(
        symbol, "NSE", "BUY", 10, 100, fee_rate=0,
        stop_price=95, strategy=strategy, db_path=path,
    )
    return path


def test_fresh_quote_updates_paper_stop_using_atr(tmp_path):
    db = make_db(tmp_path)
    client = FakeKiteClient({"NSE:INFY": quote(110)})
    result = update_paper_trailing_stops(
        client, {"NSE:INFY": 3},
        now=datetime(2026, 11, 13, 10, 0, 30, tzinfo=IST),
        db_path=db,
    )

    assert client.requested == ["NSE:INFY"]
    assert len(result["updated"]) == 1
    assert result["updated"][0]["current_stop"] == 105
    assert result["paper_only"] is True
    assert result["broker_orders_placed"] == 0
    assert get_paper_positions(db)[0]["stop_price"] == 105


def test_stale_quote_rejects_update_without_changing_stop(tmp_path):
    db = make_db(tmp_path)
    client = FakeKiteClient({
        "NSE:INFY": quote(110, "2026-11-13 09:55:00")
    })

    with pytest.raises(RuntimeError, match="Stale quote"):
        update_paper_trailing_stops(
            client, {"NSE:INFY": 3},
            now=datetime(2026, 11, 13, 10, 0, 30, tzinfo=IST),
            db_path=db,
        )

    assert get_paper_positions(db)[0]["stop_price"] == 95


def test_missing_atr_skips_position_without_changing_stop(tmp_path):
    db = make_db(tmp_path)
    client = FakeKiteClient({"NSE:INFY": quote(110)})
    result = update_paper_trailing_stops(
        client, {},
        now=datetime(2026, 11, 13, 10, 0, 30, tzinfo=IST),
        db_path=db,
    )

    assert result["skipped"] == [
        {"instrument": "NSE:INFY", "reason": "ATR_MISSING"}
    ]
    assert get_paper_positions(db)[0]["stop_price"] == 95


def test_profit_locked_stop_can_be_tightened_above_entry(tmp_path):
    db = make_db(tmp_path, strategy="SWING")
    client = FakeKiteClient({"NSE:INFY": quote(120)})
    result = update_paper_trailing_stops(
        client, {"NSE:INFY": 4},
        now=datetime(2026, 11, 13, 10, 0, 30, tzinfo=IST),
        db_path=db,
    )

    assert len(result["updated"]) == 1
    assert result["updated"][0]["current_stop"] == 110
    assert get_paper_positions(db)[0]["stop_price"] == 110


def test_no_positions_does_not_call_quote_client(tmp_path):
    db = tmp_path / "empty.db"
    initialize_ledger(50_000, db)
    client = FakeKiteClient({})
    result = update_paper_trailing_stops(client, {}, db_path=db)

    assert result["updated"] == []
    assert client.requested is None



def test_preview_returns_proposal_without_persisting_stop(tmp_path):
    db = make_db(tmp_path)
    client = FakeKiteClient({"NSE:INFY": quote(110)})
    result = update_paper_trailing_stops(
        client, {"NSE:INFY": 3},
        now=datetime(2026, 11, 13, 10, 0, 30, tzinfo=IST),
        db_path=db,
        apply=False,
    )

    assert result["applied"] is False
    assert result["updated"] == []
    assert len(result["preview"]) == 1
    assert result["preview"][0]["previous_stop"] == 95
    assert result["preview"][0]["proposed_stop"] == 105
    assert get_paper_positions(db)[0]["stop_price"] == 95


def test_preview_rejects_invalid_apply_flag(tmp_path):
    db = make_db(tmp_path)
    client = FakeKiteClient({"NSE:INFY": quote(110)})
    with pytest.raises(ValueError, match="apply must be a boolean"):
        update_paper_trailing_stops(
            client, {"NSE:INFY": 3}, db_path=db, apply="yes"
        )
