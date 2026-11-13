
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from paper_trading.ledger import initialize_ledger
from paper_trading.execution import _execute_paper_order
import paper_trading.daily_pnl_tracker as daily_pnl_tracker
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
    assert result["baseline_type"] == "OPENING"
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
    assert result["baseline_type"] == "OPENING"


def test_baseline_capture_after_market_close_is_rejected(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    with pytest.raises(RuntimeError, match="09:15–15:30"):
        capture_opening_baseline(
            FakeKiteClient({}),
            now=datetime(2026, 11, 13, 15, 31, tzinfo=IST),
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
    assert result["baseline_type"] == "OPENING"


def test_weekend_baseline_is_rejected(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    with pytest.raises(ValueError, match="weekend"):
        capture_opening_baseline(
            FakeKiteClient({}),
            now=datetime(2026, 11, 14, 9, 15, 30, tzinfo=IST),
            db_path=db_path,
        )



def test_baseline_rejects_cash_change_during_quote_fetch(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    original_calculation = daily_pnl_tracker._portfolio_equity_paise

    def change_cash_after_quotes(client, positions, available_cash, now):
        equity = original_calculation(client, positions, available_cash, now)
        with sqlite3.connect(db_path) as connection:
            connection.execute("""
                UPDATE paper_account
                SET available_cash_paise = available_cash_paise - 100
                WHERE id = 1
            """)
        return equity

    monkeypatch.setattr(
        daily_pnl_tracker,
        "_portfolio_equity_paise",
        change_cash_after_quotes,
    )

    with pytest.raises(RuntimeError, match="account changed"):
        capture_opening_baseline(
            FakeKiteClient({}),
            now=datetime(2026, 11, 13, 9, 15, 30, tzinfo=IST),
            db_path=db_path,
        )

    with sqlite3.connect(db_path) as connection:
        count = connection.execute("""
            SELECT COUNT(*)
            FROM paper_daily_pnl
            WHERE trading_day = '2026-11-13'
        """).fetchone()[0]

    assert count == 0


def test_baseline_rejects_position_change_during_quote_fetch(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)
    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0,
        db_path=db_path,
    )

    original_calculation = daily_pnl_tracker._portfolio_equity_paise

    def change_position_after_quotes(client, positions, available_cash, now):
        equity = original_calculation(client, positions, available_cash, now)
        with sqlite3.connect(db_path) as connection:
            connection.execute("""
                UPDATE paper_positions
                SET quantity = quantity + 1
                WHERE symbol = 'INFY' AND exchange = 'NSE'
            """)
        return equity

    monkeypatch.setattr(
        daily_pnl_tracker,
        "_portfolio_equity_paise",
        change_position_after_quotes,
    )

    client = FakeKiteClient({
        "NSE:INFY": make_quote(110, "2026-11-13 09:15:20"),
    })

    with pytest.raises(RuntimeError, match="account changed"):
        capture_opening_baseline(
            client,
            now=datetime(2026, 11, 13, 9, 15, 30, tzinfo=IST),
            db_path=db_path,
        )

    with sqlite3.connect(db_path) as connection:
        count = connection.execute("""
            SELECT COUNT(*)
            FROM paper_daily_pnl
            WHERE trading_day = '2026-11-13'
        """).fetchone()[0]

    assert count == 0



def test_nse_holiday_baseline_is_rejected(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    with pytest.raises(ValueError, match="exchange calendar"):
        capture_opening_baseline(
            FakeKiteClient({}),
            now=datetime(2026, 11, 10, 9, 15, 30, tzinfo=IST),
            db_path=db_path,
        )



def test_delayed_baseline_is_captured_and_labelled_when_no_trades_exist(
    tmp_path
):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    result = capture_opening_baseline(
        FakeKiteClient({}),
        now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
        db_path=db_path,
    )

    assert result["baseline_type"] == "DELAYED"
    assert result["baseline_at"] == "2026-11-13 04:30:00"
    assert result["opening_equity"] == 50_000

    pnl = update_daily_pnl(
        FakeKiteClient({}),
        now=datetime(2026, 11, 13, 10, 1, tzinfo=IST),
        db_path=db_path,
    )
    assert pnl["baseline_type"] == "DELAYED"


def test_delayed_baseline_is_rejected_if_a_trade_already_occurred(
    tmp_path
):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)
    _execute_paper_order(
        "INFY", "NSE", "BUY", 1, 100,
        fee_rate=0,
        db_path=db_path,
    )

    # 09:20 IST is 03:50 UTC, before the 10:00 IST delayed snapshot.
    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            UPDATE paper_trades
            SET executed_at = '2026-11-13 03:50:00'
        """)

    with pytest.raises(RuntimeError, match="trades already occurred"):
        capture_opening_baseline(
            FakeKiteClient({}),
            now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
            db_path=db_path,
        )

    with sqlite3.connect(db_path) as connection:
        count = connection.execute("""
            SELECT COUNT(*)
            FROM paper_daily_pnl
            WHERE trading_day = '2026-11-13'
        """).fetchone()[0]

    assert count == 0


def test_delayed_baseline_rejects_trade_after_quote_snapshot_race(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)

    original_calculation = daily_pnl_tracker._portfolio_equity_paise

    def add_trade_after_quotes(client, positions, available_cash, now):
        equity = original_calculation(client, positions, available_cash, now)
        with sqlite3.connect(db_path) as connection:
            connection.execute("""
                INSERT INTO paper_trades (
                    symbol, exchange, side, quantity, price_paise,
                    fees_paise, realized_pnl_paise, executed_at
                )
                VALUES (
                    'INFY', 'NSE', 'BUY', 1, 10000,
                    0, 0, '2026-11-13 04:29:59'
                )
            """)
        return equity

    monkeypatch.setattr(
        daily_pnl_tracker,
        "_portfolio_equity_paise",
        add_trade_after_quotes,
    )

    with pytest.raises(RuntimeError, match="trades already occurred"):
        capture_opening_baseline(
            FakeKiteClient({}),
            now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
            db_path=db_path,
        )

    with sqlite3.connect(db_path) as connection:
        count = connection.execute("""
            SELECT COUNT(*)
            FROM paper_daily_pnl
            WHERE trading_day = '2026-11-13'
        """).fetchone()[0]

    assert count == 0
