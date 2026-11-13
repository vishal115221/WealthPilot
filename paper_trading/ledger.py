
"""SQLite ledger for WealthPilot paper trading.

This module only manages paper-trading data.
It does not connect to Zerodha or place broker orders.
"""

import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from config.settings import settings


DEFAULT_DB_PATH = Path("data/paper_trading.db")


def _to_paise(amount):
    """Convert a rupee amount into integer paise."""
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Amount must be a valid number.")

    if not value.is_finite():
        raise ValueError("Amount must be finite.")

    return int(
        (value * 100).quantize(
            Decimal("1"),
            rounding=ROUND_HALF_UP,
        )
    )


def _connect(db_path=DEFAULT_DB_PATH):
    """Create a SQLite connection for the paper ledger."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=10000")
    connection.execute("PRAGMA journal_mode=WAL")

    return connection


def initialize_ledger(
    initial_capital=None,
    db_path=DEFAULT_DB_PATH,
):
    """Create ledger tables and initialize the paper account once."""

    capital = (
        settings.initial_capital_inr
        if initial_capital is None
        else initial_capital
    )

    capital_paise = _to_paise(capital)

    if capital_paise <= 0:
        raise ValueError("Initial capital must be positive.")

    with _connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_account (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                initial_capital_paise INTEGER NOT NULL,
                available_cash_paise INTEGER NOT NULL,
                realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                exchange TEXT NOT NULL,
                side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
                order_type TEXT NOT NULL,
                quantity REAL NOT NULL CHECK (quantity > 0),
                price_paise INTEGER,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER,
                symbol TEXT NOT NULL,
                exchange TEXT NOT NULL,
                side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
                quantity REAL NOT NULL CHECK (quantity > 0),
                price_paise INTEGER NOT NULL,
                fees_paise INTEGER NOT NULL DEFAULT 0,
                realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                executed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (order_id) REFERENCES paper_orders(id)
            )
        """)

        # Backward-compatible migration for existing databases.
        trade_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(paper_trades)"
            ).fetchall()
        }

        if "realized_pnl_paise" not in trade_columns:
            connection.execute("""
                ALTER TABLE paper_trades
                ADD COLUMN realized_pnl_paise INTEGER NOT NULL DEFAULT 0
            """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_positions (
                symbol TEXT NOT NULL,
                exchange TEXT NOT NULL,
                quantity REAL NOT NULL,
                average_price_paise INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (symbol, exchange)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_daily_pnl (
                trading_day TEXT PRIMARY KEY,
                opening_equity_paise INTEGER NOT NULL,
                realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                unrealized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        connection.execute("""
            INSERT OR IGNORE INTO paper_account (
                id,
                initial_capital_paise,
                available_cash_paise,
                realized_pnl_paise
            )
            VALUES (1, ?, ?, 0)
        """, (capital_paise, capital_paise))


def get_account(db_path=DEFAULT_DB_PATH):
    """Return the paper account balance in rupees.

    Return None if the ledger has not been initialized.
    """

    with _connect(db_path) as connection:
        table = connection.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'paper_account'
        """).fetchone()

        if table is None:
            return None

        row = connection.execute("""
            SELECT *
            FROM paper_account
            WHERE id = 1
        """).fetchone()

    if row is None:
        return None

    return {
        "initial_capital": row["initial_capital_paise"] / 100,
        "available_cash": row["available_cash_paise"] / 100,
        "realized_pnl": row["realized_pnl_paise"] / 100,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
