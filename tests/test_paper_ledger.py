
import sqlite3

import pytest

from paper_trading.ledger import (
    initialize_ledger,
    get_account,
)


def test_initialize_paper_account(tmp_path):
    db_path = tmp_path / "paper.db"

    initialize_ledger(
        initial_capital=50_000,
        db_path=db_path,
    )

    account = get_account(db_path)

    assert account["initial_capital"] == 50_000
    assert account["available_cash"] == 50_000
    assert account["realized_pnl"] == 0


def test_initialization_does_not_reset_existing_account(tmp_path):
    db_path = tmp_path / "paper.db"

    initialize_ledger(50_000, db_path)

    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            UPDATE paper_account
            SET available_cash_paise = 40_00000
            WHERE id = 1
        """)

    # Calling initialization again must not reset the account.
    initialize_ledger(75_000, db_path)

    account = get_account(db_path)

    assert account["initial_capital"] == 50_000
    assert account["available_cash"] == 40_000


def test_invalid_initial_capital_is_rejected(tmp_path):
    db_path = tmp_path / "paper.db"

    with pytest.raises(ValueError):
        initialize_ledger(0, db_path)


def test_negative_capital_is_rejected(tmp_path):
    db_path = tmp_path / "paper.db"

    with pytest.raises(ValueError):
        initialize_ledger(-5000, db_path)


def test_uninitialized_account_returns_none(tmp_path):
    db_path = tmp_path / "paper.db"

    assert get_account(db_path) is None


def test_all_ledger_tables_are_created(tmp_path):
    db_path = tmp_path / "paper.db"

    initialize_ledger(50_000, db_path)

    with sqlite3.connect(db_path) as connection:
        rows = connection.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
        """).fetchall()

    tables = {row[0] for row in rows}

    assert {
        "paper_account",
        "paper_orders",
        "paper_trades",
        "paper_positions",
    }.issubset(tables)


def test_daily_pnl_table_is_created(tmp_path):
    import sqlite3
    from paper_trading.ledger import initialize_ledger

    db_path = tmp_path / "daily_pnl.db"
    initialize_ledger(50_000, db_path=db_path)

    with sqlite3.connect(db_path) as connection:
        tables = {
            row[0]
            for row in connection.execute("""
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
            """).fetchall()
        }

    assert "paper_daily_pnl" in tables


def test_existing_trade_table_is_migrated_without_losing_data(tmp_path):
    db_path = tmp_path / "old_paper.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER,
                symbol TEXT NOT NULL,
                exchange TEXT NOT NULL,
                side TEXT NOT NULL,
                quantity REAL NOT NULL,
                price_paise INTEGER NOT NULL,
                fees_paise INTEGER NOT NULL DEFAULT 0,
                executed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        connection.execute("""
            INSERT INTO paper_trades (
                symbol, exchange, side, quantity, price_paise
            )
            VALUES ('INFY', 'NSE', 'SELL', 2, 12000)
        """)

    initialize_ledger(50_000, db_path=db_path)

    with sqlite3.connect(db_path) as connection:
        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(paper_trades)"
            ).fetchall()
        }

        trade = connection.execute("""
            SELECT symbol, side, realized_pnl_paise
            FROM paper_trades
            WHERE id = 1
        """).fetchone()

    assert "realized_pnl_paise" in columns
    assert trade == ("INFY", "SELL", 0)
