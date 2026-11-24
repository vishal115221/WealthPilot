
"""SQLite ledger for WealthPilot paper trading.

This module only manages paper-trading data.
It does not connect to Zerodha or place broker orders.
"""

import sqlite3
from contextlib import contextmanager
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


@contextmanager
def _connect(db_path=DEFAULT_DB_PATH):
    """Yield a SQLite connection and always close it after the transaction."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA journal_mode=WAL")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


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
                strategy TEXT NOT NULL DEFAULT 'UNATTRIBUTED',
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
                strategy TEXT NOT NULL DEFAULT 'UNATTRIBUTED',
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
        if "strategy" not in trade_columns:
            connection.execute("""
                ALTER TABLE paper_trades
                ADD COLUMN strategy TEXT NOT NULL DEFAULT 'UNATTRIBUTED'
            """)

        order_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(paper_orders)"
            ).fetchall()
        }
        if "strategy" not in order_columns:
            connection.execute("""
                ALTER TABLE paper_orders
                ADD COLUMN strategy TEXT NOT NULL DEFAULT 'UNATTRIBUTED'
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

        position_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(paper_positions)"
            ).fetchall()
        }
        if "stop_price_paise" not in position_columns:
            connection.execute("""
                ALTER TABLE paper_positions
                ADD COLUMN stop_price_paise INTEGER
            """)
        if "strategy" not in position_columns:
            connection.execute("""
                ALTER TABLE paper_positions
                ADD COLUMN strategy TEXT NOT NULL DEFAULT 'UNATTRIBUTED'
            """)
        if "mark_price_paise" not in position_columns:
            connection.execute("""
                ALTER TABLE paper_positions
                ADD COLUMN mark_price_paise INTEGER
            """)
        if "mark_updated_at" not in position_columns:
            connection.execute("""
                ALTER TABLE paper_positions
                ADD COLUMN mark_updated_at TEXT
            """)

        # A unique proposal key links an approved proposal to exactly one
        # simulated paper order. This table is additive and does not alter history.
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_proposal_executions (
                proposal_id TEXT PRIMARY KEY,
                order_id INTEGER UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (order_id) REFERENCES paper_orders(id)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_safety_controls (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                entries_halted INTEGER NOT NULL DEFAULT 0
                    CHECK (entries_halted IN (0, 1)),
                reason TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            INSERT OR IGNORE INTO paper_safety_controls (id, entries_halted)
            VALUES (1, 0)
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_capital_adjustments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                adjustment_paise INTEGER NOT NULL,
                previous_capital_paise INTEGER NOT NULL,
                new_capital_paise INTEGER NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_risk_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                symbol TEXT NOT NULL,
                exchange TEXT NOT NULL,
                strategy TEXT NOT NULL,
                market_price_paise INTEGER,
                previous_stop_paise INTEGER,
                proposed_stop_paise INTEGER,
                executed_quantity INTEGER,
                realized_pnl_paise INTEGER,
                reason TEXT NOT NULL,
                quote_timestamp TEXT,
                details TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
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

        account_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(paper_account)"
            ).fetchall()
        }
        if "reserved_margin_paise" not in account_columns:
            connection.execute("""
                ALTER TABLE paper_account
                ADD COLUMN reserved_margin_paise INTEGER NOT NULL DEFAULT 0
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



def update_paper_position_market_marks(quotes, db_path=DEFAULT_DB_PATH):
    """Persist validated cash-position quote marks without changing trade balances."""
    if not isinstance(quotes, dict):
        raise ValueError("quotes must be a mapping.")
    from datetime import datetime
    updates = []
    for key, quote in quotes.items():
        if not isinstance(quote, dict):
            raise ValueError("Each quote must be a mapping.")
        instrument = str(key).strip().upper()
        if ":" not in instrument:
            raise ValueError("Quote keys must use EXCHANGE:SYMBOL format.")
        exchange, symbol = instrument.split(":", 1)
        price = _to_paise(quote.get("last_price"))
        stamp = quote.get("quote_timestamp")
        if price <= 0 or not stamp:
            raise ValueError(f"Invalid mark for {instrument}.")
        try:
            parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"Invalid quote timestamp for {instrument}.") from None
        if parsed.tzinfo is None:
            raise ValueError(f"Quote timestamp for {instrument} must include a timezone.")
        updates.append((price, parsed.isoformat(), symbol, exchange))
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        for price, stamp, symbol, exchange in updates:
            cursor = connection.execute("""
                UPDATE paper_positions
                SET mark_price_paise=?, mark_updated_at=?
                WHERE symbol=? AND exchange=?
            """, (price, stamp, symbol, exchange))
            if cursor.rowcount != 1:
                raise ValueError(f"No open cash position exists for {exchange}:{symbol}.")
    return {"marked": len(updates), "instruments": [f"{e}:{s}" for _, _, s, e in updates]}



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

    reserved = row["reserved_margin_paise"] if "reserved_margin_paise" in row.keys() else 0
    return {
        "initial_capital": row["initial_capital_paise"] / 100,
        "available_cash": row["available_cash_paise"] / 100,
        "reserved_margin": reserved / 100,
        "realized_pnl": row["realized_pnl_paise"] / 100,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }



def get_paper_kill_switch(db_path=DEFAULT_DB_PATH):
    """Return the persistent Paper entry kill-switch state."""
    with _connect(db_path) as connection:
        row = connection.execute("""
            SELECT entries_halted, reason, updated_at
            FROM paper_safety_controls
            WHERE id = 1
        """).fetchone()
    if row is None:
        return {"entries_halted": False, "reason": None, "updated_at": None}
    return {
        "entries_halted": bool(row["entries_halted"]),
        "reason": row["reason"],
        "updated_at": row["updated_at"],
    }


def set_paper_kill_switch(enabled, reason=None, db_path=DEFAULT_DB_PATH):
    """Persistently halt or resume new Paper BUY entries."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean.")
    if reason is not None:
        reason = str(reason).strip() or None
        if len(reason or "") > 250:
            raise ValueError("Kill-switch reason must be at most 250 characters.")
    with _connect(db_path) as connection:
        connection.execute("""
            INSERT INTO paper_safety_controls (id, entries_halted, reason)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                entries_halted = excluded.entries_halted,
                reason = excluded.reason,
                updated_at = CURRENT_TIMESTAMP
        """, (int(enabled), reason if enabled else None))
    return get_paper_kill_switch(db_path)


def set_position_stop_loss(symbol, exchange, stop_price, db_path=DEFAULT_DB_PATH):
    """Set or update a long Paper position stop below its average cost."""
    symbol = str(symbol).strip().upper()
    exchange = str(exchange).strip().upper()
    stop_paise = _to_paise(stop_price)
    if not symbol or not exchange or stop_paise <= 0:
        raise ValueError("A valid symbol, exchange and positive stop are required.")
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("""
            SELECT average_price_paise
            FROM paper_positions
            WHERE symbol = ? AND exchange = ?
        """, (symbol, exchange)).fetchone()
        if row is None:
            raise ValueError("Paper position does not exist.")
        if stop_paise >= row["average_price_paise"]:
            raise ValueError("Stop price must be below the position average cost.")
        connection.execute("""
            UPDATE paper_positions
            SET stop_price_paise = ?, updated_at = CURRENT_TIMESTAMP
            WHERE symbol = ? AND exchange = ?
        """, (stop_paise, symbol, exchange))
    return True


def tighten_position_stop_loss(
    symbol,
    exchange,
    stop_price,
    current_price,
    db_path=DEFAULT_DB_PATH,
):
    """Persist a strictly tighter stop for an existing long Paper position.

    The stop may move above entry after profit locking, but it must remain
    below the validated current market price and can never move backwards.
    """
    symbol = str(symbol).strip().upper()
    exchange = str(exchange).strip().upper()
    stop_paise = _to_paise(stop_price)
    market_paise = _to_paise(current_price)
    if not symbol or not exchange or stop_paise <= 0 or market_paise <= 0:
        raise ValueError("A valid instrument, stop and market price are required.")
    if stop_paise >= market_paise:
        raise ValueError("Trailing stop must remain below the current market price.")

    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("""
            SELECT stop_price_paise
            FROM paper_positions
            WHERE symbol = ? AND exchange = ?
        """, (symbol, exchange)).fetchone()
        if row is None:
            raise ValueError("Paper position does not exist.")
        existing_stop = row["stop_price_paise"]
        if existing_stop is None:
            raise ValueError("Position has no initial stop-loss; configure it first.")
        if stop_paise <= existing_stop:
            return {
                "updated": False,
                "reason": "STOP_NOT_TIGHTER",
                "stop_price": existing_stop / 100,
            }
        connection.execute("""
            UPDATE paper_positions
            SET stop_price_paise = ?, updated_at = CURRENT_TIMESTAMP
            WHERE symbol = ? AND exchange = ?
        """, (stop_paise, symbol, exchange))

    return {
        "updated": True,
        "reason": "TRAILING_STOP_TIGHTENED",
        "stop_price": stop_paise / 100,
    }



def adjust_paper_capital(new_capital, note=None, db_path=DEFAULT_DB_PATH):
    """Increase/decrease paper allocation without altering trade history.

    Decreases are limited to uninvested available cash. Realized P&L is kept
    separate from capital contributions/withdrawals.
    """
    new_capital_paise = _to_paise(new_capital)
    if new_capital_paise <= 0:
        raise ValueError("Paper capital must be greater than zero.")
    note = str(note or "").strip() or None
    if note and len(note) > 250:
        raise ValueError("Adjustment note must be at most 250 characters.")

    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("""
            SELECT initial_capital_paise, available_cash_paise
            FROM paper_account WHERE id = 1
        """).fetchone()
        if row is None:
            raise RuntimeError("Paper account is not initialized.")
        old_capital = row["initial_capital_paise"]
        delta = new_capital_paise - old_capital
        if delta == 0:
            return {
                "changed": False,
                "previous_capital": old_capital / 100,
                "new_capital": old_capital / 100,
                "adjustment": 0.0,
                "available_cash": row["available_cash_paise"] / 100,
            }
        if delta < 0 and -delta > row["available_cash_paise"]:
            raise ValueError(
                "Cannot reduce capital below the amount tied up in open positions. "
                f"Maximum withdrawable: ₹{row['available_cash_paise'] / 100:.2f}."
            )
        new_cash = row["available_cash_paise"] + delta
        if new_cash < 0:
            raise ValueError("Insufficient available paper cash for this reduction.")
        connection.execute("""
            UPDATE paper_account
            SET initial_capital_paise = ?,
                available_cash_paise = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        """, (new_capital_paise, new_cash))
        connection.execute("""
            INSERT INTO paper_capital_adjustments (
                adjustment_paise, previous_capital_paise,
                new_capital_paise, note
            ) VALUES (?, ?, ?, ?)
        """, (delta, old_capital, new_capital_paise, note))

    return {
        "changed": True,
        "previous_capital": old_capital / 100,
        "new_capital": new_capital_paise / 100,
        "adjustment": delta / 100,
        "available_cash": new_cash / 100,
    }


def record_paper_risk_event(
    event_type, symbol, exchange, strategy, reason, *,
    market_price=None, previous_stop=None, proposed_stop=None,
    executed_quantity=None, realized_pnl=None, quote_timestamp=None,
    details=None, db_path=DEFAULT_DB_PATH,
):
    """Append an immutable Paper risk-management audit event."""
    import json
    event_type = str(event_type).strip().upper()
    allowed = {"STOP_CALCULATED", "STOP_UNCHANGED", "STOP_MODIFIED",
               "STOP_SKIPPED", "STOP_EXIT", "WORKER_STARTED",
               "WORKER_STOPPED", "WORKER_HEARTBEAT", "WORKER_ERROR"}
    if event_type not in allowed:
        raise ValueError("Unsupported Paper risk audit event.")
    values = {
        "market_price_paise": _to_paise(market_price) if market_price is not None else None,
        "previous_stop_paise": _to_paise(previous_stop) if previous_stop is not None else None,
        "proposed_stop_paise": _to_paise(proposed_stop) if proposed_stop is not None else None,
        "realized_pnl_paise": _to_paise(realized_pnl) if realized_pnl is not None else None,
    }
    if executed_quantity is not None:
        quantity = Decimal(str(executed_quantity))
        if not quantity.is_finite() or quantity <= 0 or quantity != quantity.to_integral_value():
            raise ValueError("Audit quantity must be a positive whole number.")
        executed_quantity = int(quantity)
    with _connect(db_path) as connection:
        connection.execute("""
            INSERT INTO paper_risk_audit (
                event_type, symbol, exchange, strategy, market_price_paise,
                previous_stop_paise, proposed_stop_paise, executed_quantity,
                realized_pnl_paise, reason, quote_timestamp, details
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            event_type, str(symbol).upper(), str(exchange).upper(),
            str(strategy).upper(), values["market_price_paise"],
            values["previous_stop_paise"], values["proposed_stop_paise"],
            executed_quantity, values["realized_pnl_paise"], str(reason),
            str(quote_timestamp) if quote_timestamp is not None else None,
            json.dumps(details or {}, sort_keys=True, default=str),
        ))
    return True


def get_paper_risk_audit(limit=500, db_path=DEFAULT_DB_PATH):
    """Return recent Paper risk audit events, newest first."""
    if not isinstance(limit, int) or not 1 <= limit <= 5000:
        raise ValueError("limit must be between 1 and 5000.")
    with _connect(db_path) as connection:
        rows = connection.execute("""
            SELECT * FROM paper_risk_audit ORDER BY id DESC LIMIT ?
        """, (limit,)).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        for field in ("market_price", "previous_stop", "proposed_stop", "realized_pnl"):
            raw = item.pop(field + "_paise", None)
            item[field] = raw / 100 if raw is not None else None
        result.append(item)
    return result
