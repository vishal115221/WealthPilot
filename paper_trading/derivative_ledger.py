"""Contract-aware derivative paper ledger.

This is a storage/accounting foundation only. It intentionally does not expose
order execution or broker APIs. Derivative capital is explicitly allocated to
a separate sub-account so cash-equity buying power cannot be double-counted.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from paper_trading.ledger import DEFAULT_DB_PATH, _connect
from paper_trading.instrument_models import PaperInstrument


def _money_paise(value, field):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} must be numeric.") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{field} must be finite and non-negative.")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def initialize_derivative_ledger(allocation, db_path=DEFAULT_DB_PATH):
    """Create derivative sub-account with explicit one-time capital allocation."""
    capital = _money_paise(allocation, "allocation")
    if capital <= 0:
        raise ValueError("Derivative allocation must be greater than zero.")
    with _connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_derivative_account (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                initial_capital_paise INTEGER NOT NULL CHECK (initial_capital_paise > 0),
                available_cash_paise INTEGER NOT NULL CHECK (available_cash_paise >= 0),
                reserved_margin_paise INTEGER NOT NULL DEFAULT 0 CHECK (reserved_margin_paise >= 0),
                realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_derivative_positions (
                contract_key TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                exchange TEXT NOT NULL CHECK (exchange = 'NFO'),
                instrument_kind TEXT NOT NULL CHECK (instrument_kind IN ('FUTURE', 'OPTION')),
                strategy TEXT NOT NULL CHECK (strategy IN ('FUTURES', 'OPTIONS')),
                underlying TEXT NOT NULL,
                expiry TEXT NOT NULL,
                strike TEXT,
                option_right TEXT CHECK (option_right IN ('CALL', 'PUT') OR option_right IS NULL),
                lot_size INTEGER NOT NULL CHECK (lot_size > 1),
                lots INTEGER NOT NULL CHECK (lots > 0),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                average_price_paise INTEGER NOT NULL CHECK (average_price_paise > 0),
                mark_price_paise INTEGER,
                mark_updated_at TEXT,
                stop_price_paise INTEGER,
                margin_reserved_paise INTEGER NOT NULL DEFAULT 0 CHECK (margin_reserved_paise >= 0),
                strategy_version TEXT,
                execution_managed INTEGER NOT NULL DEFAULT 0 CHECK (execution_managed IN (0, 1)),
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        position_columns = {row["name"] for row in connection.execute("PRAGMA table_info(paper_derivative_positions)").fetchall()}
        if "mark_updated_at" not in position_columns:
            connection.execute("ALTER TABLE paper_derivative_positions ADD COLUMN mark_updated_at TEXT")
        if "execution_managed" not in position_columns:
            connection.execute("ALTER TABLE paper_derivative_positions ADD COLUMN execution_managed INTEGER NOT NULL DEFAULT 0")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_derivative_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contract_key TEXT NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
                lots INTEGER NOT NULL CHECK (lots > 0),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                price_paise INTEGER NOT NULL CHECK (price_paise > 0),
                fees_paise INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                strategy TEXT NOT NULL,
                strategy_version TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_derivative_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL REFERENCES paper_derivative_orders(id),
                contract_key TEXT NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
                lots INTEGER NOT NULL CHECK (lots > 0),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                price_paise INTEGER NOT NULL CHECK (price_paise > 0),
                fees_paise INTEGER NOT NULL DEFAULT 0,
                realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
                strategy TEXT NOT NULL,
                strategy_version TEXT,
                executed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            INSERT OR IGNORE INTO paper_derivative_account
                (id, initial_capital_paise, available_cash_paise)
            VALUES (1, ?, ?)
        """, (capital, capital))
    return get_derivative_account(db_path)


def get_derivative_account(db_path=DEFAULT_DB_PATH):
    with _connect(db_path) as connection:
        row = connection.execute("""
            SELECT * FROM paper_derivative_account WHERE id = 1
        """).fetchone()
    if row is None:
        return None
    return {
        "initial_capital": row["initial_capital_paise"] / 100,
        "available_cash": row["available_cash_paise"] / 100,
        "reserved_margin": row["reserved_margin_paise"] / 100,
        "realized_pnl": row["realized_pnl_paise"] / 100,
    }


def record_derivative_position(
    instrument: PaperInstrument, *, lots, average_price,
    margin_reserved=0, stop_price=None, strategy_version=None,
    db_path=DEFAULT_DB_PATH,
):
    """Persist a validated contract snapshot; does not execute or debit cash."""
    if not isinstance(instrument, PaperInstrument) or instrument.kind == "CASH":
        raise ValueError("A validated NFO futures/options instrument is required.")
    quantity = instrument.validate_lot_quantity(lots)
    price = instrument.validate_price(average_price)
    stop = instrument.validate_price(stop_price) if stop_price is not None else None
    if stop is not None and instrument.kind == "OPTION" and stop >= price:
        raise ValueError("Long-option stop must be below its average premium.")
    margin_paise = _money_paise(margin_reserved, "margin_reserved")
    if strategy_version is not None:
        strategy_version = str(strategy_version).strip()
        if not strategy_version or len(strategy_version) > 100:
            raise ValueError("strategy_version must contain 1 to 100 characters.")
    with _connect(db_path) as connection:
        connection.execute("""
            INSERT INTO paper_derivative_positions (
                contract_key, symbol, exchange, instrument_kind, strategy,
                underlying, expiry, strike, option_right, lot_size, lots,
                quantity, average_price_paise, stop_price_paise,
                margin_reserved_paise, strategy_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(contract_key) DO UPDATE SET
                lots = excluded.lots,
                quantity = excluded.quantity,
                average_price_paise = excluded.average_price_paise,
                stop_price_paise = excluded.stop_price_paise,
                margin_reserved_paise = excluded.margin_reserved_paise,
                strategy_version = excluded.strategy_version,
                updated_at = CURRENT_TIMESTAMP
        """, (
            instrument.contract_key, instrument.symbol, instrument.exchange,
            instrument.kind, instrument.strategy, str(instrument.underlying).upper(),
            instrument.expiry.isoformat(), str(instrument.strike) if instrument.strike is not None else None,
            instrument.option_right, instrument.lot_size, lots, quantity,
            int((price * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            int((stop * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) if stop is not None else None,
            margin_paise, strategy_version,
        ))
    return get_derivative_positions(db_path)


def get_derivative_positions(db_path=DEFAULT_DB_PATH):
    with _connect(db_path) as connection:
        rows = connection.execute("""
            SELECT * FROM paper_derivative_positions ORDER BY contract_key
        """).fetchall()
    return [dict(row) for row in rows]
