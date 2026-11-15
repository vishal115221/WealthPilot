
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



def test_positions_get_stop_loss_column_and_kill_switch_on_initialization(tmp_path):
    from paper_trading.ledger import get_paper_kill_switch

    db_path = tmp_path / "safety.db"
    initialize_ledger(50_000, db_path=db_path)

    with sqlite3.connect(db_path) as connection:
        columns = {
            row[1] for row in connection.execute(
                "PRAGMA table_info(paper_positions)"
            ).fetchall()
        }

    assert "stop_price_paise" in columns
    assert get_paper_kill_switch(db_path)["entries_halted"] is False


def test_existing_positions_are_migrated_without_data_loss(tmp_path):
    db_path = tmp_path / "legacy_positions.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE paper_positions (
                symbol TEXT NOT NULL,
                exchange TEXT NOT NULL,
                quantity REAL NOT NULL,
                average_price_paise INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (symbol, exchange)
            )
        """)
        connection.execute("""
            INSERT INTO paper_positions (symbol, exchange, quantity, average_price_paise)
            VALUES ('INFY', 'NSE', 10, 10000)
        """)

    initialize_ledger(50_000, db_path=db_path)

    with sqlite3.connect(db_path) as connection:
        row = connection.execute("""
            SELECT symbol, quantity, average_price_paise, stop_price_paise
            FROM paper_positions
        """).fetchone()

    assert row == ("INFY", 10.0, 10000, None)


def test_kill_switch_persists_and_can_be_resumed(tmp_path):
    from paper_trading.ledger import get_paper_kill_switch, set_paper_kill_switch

    db_path = tmp_path / "kill.db"
    initialize_ledger(50_000, db_path=db_path)

    halted = set_paper_kill_switch(True, "Manual emergency stop", db_path)
    assert halted["entries_halted"] is True
    assert halted["reason"] == "Manual emergency stop"
    assert get_paper_kill_switch(db_path)["entries_halted"] is True

    resumed = set_paper_kill_switch(False, db_path=db_path)
    assert resumed["entries_halted"] is False
    assert resumed["reason"] is None


def test_kill_switch_rejects_non_boolean_value(tmp_path):
    from paper_trading.ledger import set_paper_kill_switch

    db_path = tmp_path / "kill_invalid.db"
    initialize_ledger(50_000, db_path=db_path)
    with pytest.raises(ValueError, match="boolean"):
        set_paper_kill_switch(1, db_path=db_path)


def test_trailing_stop_persistence_only_allows_tightening(tmp_path):
    from paper_trading.ledger import tighten_position_stop_loss
    from paper_trading.execution import _execute_paper_order, get_paper_positions

    db_path = tmp_path / "trailing.db"
    initialize_ledger(50_000, db_path)
    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100, fee_rate=0,
        stop_price=95, db_path=db_path,
    )

    tightened = tighten_position_stop_loss(
        "INFY", "NSE", 102, 110, db_path
    )
    assert tightened["updated"] is True
    assert get_paper_positions(db_path)[0]["stop_price"] == 102

    ignored = tighten_position_stop_loss(
        "INFY", "NSE", 99, 110, db_path
    )
    assert ignored["updated"] is False
    assert get_paper_positions(db_path)[0]["stop_price"] == 102


def test_trailing_stop_cannot_be_at_or_above_market(tmp_path):
    from paper_trading.ledger import tighten_position_stop_loss
    from paper_trading.execution import _execute_paper_order

    db_path = tmp_path / "trailing_market.db"
    initialize_ledger(50_000, db_path)
    _execute_paper_order(
        "INFY", "NSE", "BUY", 1, 100, fee_rate=0,
        stop_price=95, db_path=db_path,
    )

    with pytest.raises(ValueError, match="below the current market"):
        tighten_position_stop_loss("INFY", "NSE", 110, 110, db_path)


def test_paper_capital_can_be_increased(tmp_path):
    from paper_trading.ledger import adjust_paper_capital

    db_path = tmp_path / "increase_capital.db"
    initialize_ledger(50_000, db_path)
    result = adjust_paper_capital(75_000, "Add paper funds", db_path)
    account = get_account(db_path)

    assert result["changed"] is True
    assert result["adjustment"] == 25_000
    assert account["initial_capital"] == 75_000
    assert account["available_cash"] == 75_000


def test_paper_capital_can_be_reduced_from_uninvested_cash(tmp_path):
    from paper_trading.ledger import adjust_paper_capital
    from paper_trading.execution import _execute_paper_order

    db_path = tmp_path / "reduce_capital.db"
    initialize_ledger(50_000, db_path)
    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100, fee_rate=0, db_path=db_path
    )

    result = adjust_paper_capital(40_000, "Reduce allocation", db_path)
    account = get_account(db_path)

    assert result["adjustment"] == -10_000
    assert account["initial_capital"] == 40_000
    assert account["available_cash"] == 39_000


def test_paper_capital_reduction_cannot_withdraw_invested_funds(tmp_path):
    from paper_trading.ledger import adjust_paper_capital
    from paper_trading.execution import _execute_paper_order, get_paper_positions

    db_path = tmp_path / "unsafe_reduce.db"
    initialize_ledger(50_000, db_path)
    _execute_paper_order(
        "INFY", "NSE", "BUY", 100, 100, fee_rate=0, db_path=db_path
    )

    # Reducing by ₹10,000 is safe because ₹40,000 remains uninvested.
    # Trying to withdraw ₹45,000 would dip into the ₹10,000 position value.
    safe = adjust_paper_capital(40_000, db_path=db_path)
    assert safe["changed"] is True
    assert safe["available_cash"] == 30_000

    with pytest.raises(ValueError, match="open positions"):
        adjust_paper_capital(5_000, db_path=db_path)

    account = get_account(db_path)
    assert account["initial_capital"] == 40_000
    assert account["available_cash"] == 30_000
    assert len(get_paper_positions(db_path)) == 1


def test_paper_capital_adjustment_does_not_change_realized_pnl(tmp_path):
    from paper_trading.ledger import adjust_paper_capital
    from paper_trading.execution import _execute_paper_order

    db_path = tmp_path / "pnl_adjustment.db"
    initialize_ledger(50_000, db_path)
    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100, fee_rate=0, db_path=db_path
    )
    _execute_paper_order(
        "INFY", "NSE", "SELL", 5, 110, fee_rate=0, db_path=db_path
    )
    before = get_account(db_path)["realized_pnl"]

    adjust_paper_capital(60_000, db_path=db_path)
    after = get_account(db_path)

    assert after["realized_pnl"] == before == 50
    assert after["initial_capital"] == 60_000


def test_paper_capital_adjustment_is_recorded(tmp_path):
    from paper_trading.ledger import adjust_paper_capital

    db_path = tmp_path / "capital_history.db"
    initialize_ledger(50_000, db_path)
    adjust_paper_capital(55_000, "Test contribution", db_path)

    with sqlite3.connect(db_path) as connection:
        row = connection.execute("""
            SELECT adjustment_paise, previous_capital_paise,
                   new_capital_paise, note
            FROM paper_capital_adjustments
        """).fetchone()

    assert row == (500000, 5000000, 5500000, "Test contribution")


def test_paper_capital_must_remain_positive(tmp_path):
    from paper_trading.ledger import adjust_paper_capital

    db_path = tmp_path / "invalid_adjustment.db"
    initialize_ledger(50_000, db_path)
    with pytest.raises(ValueError, match="greater than zero"):
        adjust_paper_capital(0, db_path)
