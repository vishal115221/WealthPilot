import sqlite3

import pytest

from paper_trading.execution import (
    _execute_paper_order,
    get_paper_positions,
    get_paper_trades,
)
from paper_trading.ledger import initialize_ledger
from trading_modes.portfolio import get_paper_portfolio


def test_strategy_is_recorded_on_orders_trades_and_positions(tmp_path):
    db_path = tmp_path / "strategy.db"
    initialize_ledger(50_000, db_path)

    result = _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0, stop_price=95, strategy="SWING", db_path=db_path,
    )

    assert result["status"] == "FILLED"
    assert get_paper_positions(db_path)[0]["strategy"] == "SWING"
    assert get_paper_trades(db_path)[0]["strategy"] == "SWING"
    portfolio = get_paper_portfolio(db_path)
    assert portfolio["orders"][0]["strategy"] == "SWING"


def test_same_symbol_cannot_be_reassigned_to_another_strategy_until_closed(tmp_path):
    db_path = tmp_path / "strategy_conflict.db"
    initialize_ledger(50_000, db_path)
    _execute_paper_order(
        "INFY", "NSE", "BUY", 2, 100,
        fee_rate=0, stop_price=95, strategy="INTRADAY", db_path=db_path,
    )

    with pytest.raises(ValueError, match="already belongs to strategy INTRADAY"):
        _execute_paper_order(
            "INFY", "NSE", "BUY", 1, 100,
            fee_rate=0, stop_price=95, strategy="SWING", db_path=db_path,
        )

    with pytest.raises(ValueError, match="already belongs to strategy INTRADAY"):
        _execute_paper_order(
            "INFY", "NSE", "SELL", 1, 110,
            fee_rate=0, strategy="SWING", db_path=db_path,
        )

    assert get_paper_positions(db_path)[0]["quantity"] == 2


def test_strategy_attribution_is_validated(tmp_path):
    db_path = tmp_path / "invalid_strategy.db"
    initialize_ledger(50_000, db_path)

    with pytest.raises(ValueError, match="Strategy must be"):
        _execute_paper_order(
            "INFY", "NSE", "BUY", 1, 100,
            strategy="OPTIONS", db_path=db_path,
        )


def test_strategy_summary_separates_intraday_and_swing(tmp_path):
    db_path = tmp_path / "strategy_summary.db"
    initialize_ledger(50_000, db_path)

    _execute_paper_order(
        "INFY", "NSE", "BUY", 2, 100,
        fee_rate=0, stop_price=95, strategy="INTRADAY", db_path=db_path,
    )
    _execute_paper_order(
        "INFY", "NSE", "SELL", 2, 110,
        fee_rate=0, strategy="INTRADAY", db_path=db_path,
    )
    _execute_paper_order(
        "TCS", "NSE", "BUY", 1, 200,
        fee_rate=0, stop_price=190, strategy="SWING", db_path=db_path,
    )

    summary = get_paper_portfolio(db_path)["strategy_summary"]
    assert summary["INTRADAY"] == {
        "realized_pnl": 20.0,
        "trade_count": 2,
        "open_positions": 0,
        "deployed_cost": 0.0,
    }
    assert summary["SWING"]["realized_pnl"] == 0
    assert summary["SWING"]["trade_count"] == 1
    assert summary["SWING"]["open_positions"] == 1
    assert summary["SWING"]["deployed_cost"] == 200
    assert summary["UNATTRIBUTED"]["trade_count"] == 0


def test_legacy_rows_are_preserved_and_marked_unattributed(tmp_path):
    db_path = tmp_path / "legacy_strategy.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE paper_account (
                id INTEGER PRIMARY KEY,
                initial_capital_paise INTEGER NOT NULL,
                available_cash_paise INTEGER NOT NULL,
                realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            INSERT INTO paper_account
            (id, initial_capital_paise, available_cash_paise, realized_pnl_paise)
            VALUES (1, 5000000, 5000000, 0)
        """)
        connection.execute("""
            CREATE TABLE paper_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL, exchange TEXT NOT NULL,
                side TEXT NOT NULL, order_type TEXT NOT NULL,
                quantity REAL NOT NULL, price_paise INTEGER,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            CREATE TABLE paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER, symbol TEXT NOT NULL, exchange TEXT NOT NULL,
                side TEXT NOT NULL, quantity REAL NOT NULL,
                price_paise INTEGER NOT NULL, fees_paise INTEGER NOT NULL DEFAULT 0,
                realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                executed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            INSERT INTO paper_orders
            (symbol, exchange, side, order_type, quantity, price_paise, status)
            VALUES ('INFY', 'NSE', 'BUY', 'MARKET', 2, 10000, 'FILLED')
        """)
        connection.execute("""
            INSERT INTO paper_trades
            (symbol, exchange, side, quantity, price_paise)
            VALUES ('INFY', 'NSE', 'BUY', 2, 10000)
        """)
        connection.execute("""
            CREATE TABLE paper_positions (
                symbol TEXT NOT NULL, exchange TEXT NOT NULL,
                quantity REAL NOT NULL, average_price_paise INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (symbol, exchange)
            )
        """)
        connection.execute("""
            INSERT INTO paper_positions
            (symbol, exchange, quantity, average_price_paise)
            VALUES ('INFY', 'NSE', 2, 10000)
        """)

    initialize_ledger(75_000, db_path)

    with sqlite3.connect(db_path) as connection:
        order_strategy = connection.execute(
            "SELECT strategy FROM paper_orders WHERE id = 1"
        ).fetchone()[0]
        trade_strategy = connection.execute(
            "SELECT strategy FROM paper_trades WHERE id = 1"
        ).fetchone()[0]
        position_strategy = connection.execute(
            "SELECT strategy FROM paper_positions WHERE symbol = 'INFY'"
        ).fetchone()[0]
        original_capital = connection.execute(
            "SELECT initial_capital_paise FROM paper_account WHERE id = 1"
        ).fetchone()[0]

    assert (order_strategy, trade_strategy, position_strategy) == (
        "UNATTRIBUTED", "UNATTRIBUTED", "UNATTRIBUTED"
    )
    assert original_capital == 5_000_000



def test_safe_execution_preserves_strategy_attribution(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from paper_trading.daily_pnl_tracker import capture_opening_baseline
    from paper_trading import safe_execution
    from paper_trading.safe_execution import execute_approved_paper_order

    # This test exercises the documented direct MANUAL-mode entry point.
    monkeypatch.setattr(
        safe_execution, "get_operating_mode", lambda **kwargs: "MANUAL"
    )

    class FakeQuoteClient:
        def quote(self, instruments):
            return {
                instrument: {
                    "last_price": 100,
                    "timestamp": "2026-11-13 09:16:20",
                }
                for instrument in instruments
            }

    db_path = tmp_path / "safe_strategy.db"
    initialize_ledger(50_000, db_path)
    now = datetime(2026, 11, 13, 9, 16, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
    capture_opening_baseline(
        FakeQuoteClient(),
        now=datetime(2026, 11, 13, 9, 15, 30, tzinfo=ZoneInfo("Asia/Kolkata")),
        db_path=db_path,
    )
    result = execute_approved_paper_order(
        symbol="INFY",
        exchange="NSE",
        quantity=10,
        entry_price=100,
        stop_price=95,
        quote_client=FakeQuoteClient(),
        fee_rate=0,
        db_path=db_path,
        now=now,
        strategy="SWING",
        explicit_user_action=True,
    )

    assert result["status"] == "FILLED"
    assert get_paper_positions(db_path)[0]["strategy"] == "SWING"
    assert get_paper_trades(db_path)[0]["strategy"] == "SWING"


def test_portfolio_applies_strategy_schema_migration_before_summary(tmp_path):
    db_path = tmp_path / "pre_attribution_portfolio.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE paper_account (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                initial_capital_paise INTEGER NOT NULL,
                available_cash_paise INTEGER NOT NULL,
                realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            INSERT INTO paper_account
            (id, initial_capital_paise, available_cash_paise, realized_pnl_paise)
            VALUES (1, 5000000, 5000000, 0)
        """)
        connection.execute("""
            CREATE TABLE paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER, symbol TEXT NOT NULL, exchange TEXT NOT NULL,
                side TEXT NOT NULL, quantity REAL NOT NULL,
                price_paise INTEGER NOT NULL, fees_paise INTEGER NOT NULL DEFAULT 0,
                realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                executed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            CREATE TABLE paper_positions (
                symbol TEXT NOT NULL, exchange TEXT NOT NULL,
                quantity REAL NOT NULL, average_price_paise INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (symbol, exchange)
            )
        """)

    portfolio = get_paper_portfolio(db_path)

    assert portfolio["available"] is True
    assert portfolio["account"]["initial_capital"] == 50_000
    assert portfolio["account"]["available_cash"] == 50_000
    assert portfolio["strategy_summary"]["INTRADAY"]["trade_count"] == 0
    assert portfolio["strategy_summary"]["SWING"]["trade_count"] == 0
    assert portfolio["strategy_summary"]["UNATTRIBUTED"]["trade_count"] == 0

    with sqlite3.connect(db_path) as connection:
        trade_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(paper_trades)")
        }
    assert "strategy" in trade_columns
