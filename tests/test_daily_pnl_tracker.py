
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from paper_trading.ledger import initialize_ledger
from paper_trading.execution import _execute_paper_order
from paper_trading.daily_pnl_tracker import (
    capture_opening_baseline,
    update_daily_pnl,
)


IST = ZoneInfo("Asia/Kolkata")


class FakeKiteClient:
    def __init__(self, response):
        self.response = response
        self.requested_instruments = None

    def quote(self, instruments):
        self.requested_instruments = instruments
        return self.response


def make_quote(price, timestamp):
    return {
        "last_price": price,
        "timestamp": timestamp,
    }


def test_capture_opening_baseline_without_positions(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    client = FakeKiteClient({})
    now = datetime(2026, 11, 13, 9, 15, 30, tzinfo=IST)

    result = capture_opening_baseline(
        client,
        now=now,
        db_path=db_path,
    )

    assert result["opening_equity"] == 50_000
    assert result["trading_day"] == "2026-11-13"
    assert client.requested_instruments is None


def test_baseline_uses_cash_and_open_position_market_value(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0,
        db_path=db_path,
    )

    client = FakeKiteClient({
        "NSE:INFY": make_quote(110, "2026-11-13 09:15:20"),
    })

    result = capture_opening_baseline(
        client,
        now=datetime(2026, 11, 13, 9, 15, 30, tzinfo=IST),
        db_path=db_path,
    )

    # Cash 49,000 + market value 1,100.
    assert result["opening_equity"] == 50_100


def test_late_baseline_capture_is_rejected(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    with pytest.raises(RuntimeError, match="09:15 and 09:16"):
        capture_opening_baseline(
            FakeKiteClient({}),
            now=datetime(2026, 11, 13, 9, 20, tzinfo=IST),
            db_path=db_path,
        )


def test_existing_baseline_cannot_be_overwritten(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    client = FakeKiteClient({})
    now = datetime(2026, 11, 13, 9, 15, 30, tzinfo=IST)

    capture_opening_baseline(
        client,
        now=now,
        db_path=db_path,
    )

    with pytest.raises(RuntimeError, match="already exists"):
        capture_opening_baseline(
            client,
            now=now,
            db_path=db_path,
        )


def test_daily_pnl_requires_opening_baseline(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    with pytest.raises(RuntimeError, match="baseline is unavailable"):
        update_daily_pnl(
            FakeKiteClient({}),
            now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
            db_path=db_path,
        )


def test_daily_pnl_calculates_equity_and_realized_component(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0,
        db_path=db_path,
    )

    baseline_client = FakeKiteClient({
        "NSE:INFY": make_quote(110, "2026-11-13 09:15:20"),
    })

    capture_opening_baseline(
        baseline_client,
        now=datetime(2026, 11, 13, 9, 15, 30, tzinfo=IST),
        db_path=db_path,
    )

    _execute_paper_order(
        "INFY", "NSE", "SELL", 5, 120,
        fee_rate=0,
        db_path=db_path,
    )

    # 09:15:30 IST = 03:45:30 UTC.
    # Set the SELL trade timestamp to 03:45:45 UTC,
    # which is 15 seconds after the opening baseline.
    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            UPDATE paper_trades
            SET executed_at = '2026-11-13 03:45:45'
            WHERE side = 'SELL'
        """)

    update_client = FakeKiteClient({
        "NSE:INFY": make_quote(110, "2026-11-13 09:16:20"),
    })

    result = update_daily_pnl(
        update_client,
        now=datetime(2026, 11, 13, 9, 16, 30, tzinfo=IST),
        db_path=db_path,
    )

    # Opening equity: 49,000 cash + 1,100 market value = 50,100.
    # Current equity: 49,600 cash + 550 market value = 50,150.
    assert result["opening_equity"] == 50_100
    assert result["current_equity"] == 50_150
    assert result["daily_pnl"] == 50
    assert result["realized_pnl"] == 100
    assert result["unrealized_and_mark_to_market_pnl"] == -50


def test_weekend_baseline_is_rejected(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    with pytest.raises(ValueError, match="weekend"):
        capture_opening_baseline(
            FakeKiteClient({}),
            now=datetime(2026, 11, 14, 9, 15, 30, tzinfo=IST),
            db_path=db_path,
        )
