"""Contract-aware derivative paper ledger.

This is a storage/accounting foundation only. It intentionally does not expose
order execution or broker APIs. Cash equity and derivatives use one shared Paper account and one portfolio-wide
entry kill switch.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from paper_trading.ledger import DEFAULT_DB_PATH, _connect, initialize_ledger, get_account
from paper_trading.instrument_models import PaperInstrument


def _money_paise(value, field):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} must be numeric.") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{field} must be finite and non-negative.")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def initialize_derivative_ledger(allocation=None, db_path=DEFAULT_DB_PATH):
    """Initialize derivative schemas against the single shared Paper cash account.

    allocation is accepted only as a backwards-compatible assertion when
    creating the shared account. It never creates a separate F&O allocation.
    If a cash account already exists, a different amount is rejected.
    """
    if allocation is not None:
        capital = _money_paise(allocation, "allocation")
        if capital <= 0:
            raise ValueError("Shared Paper capital must be greater than zero.")
    else:
        capital = None

    shared = get_account(db_path)
    if shared is None:
        if capital is None:
            raise RuntimeError(
                "Shared Paper account is not initialized. Initialize the cash Paper account first."
            )
        initialize_ledger(allocation, db_path)
        shared = get_account(db_path)
    elif capital is not None and capital != _money_paise(shared["initial_capital"], "initial_capital"):
        raise ValueError(
            "F&O uses the existing shared Paper capital. It cannot receive a separate allocation."
        )

    with _connect(db_path) as connection:
        columns = {row["name"] for row in connection.execute(
            "PRAGMA table_info(paper_account)"
        ).fetchall()}
        if "reserved_margin_paise" not in columns:
            connection.execute(
                "ALTER TABLE paper_account ADD COLUMN reserved_margin_paise INTEGER NOT NULL DEFAULT 0"
            )
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_derivative_positions (
                contract_key TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                exchange TEXT NOT NULL CHECK (exchange = 'NFO'),
                instrument_kind TEXT NOT NULL CHECK (instrument_kind IN ('FUTURE', 'OPTION')),
                strategy TEXT NOT NULL CHECK (strategy IN ('FUTURES', 'OPTIONS')),
                holding_style TEXT NOT NULL DEFAULT 'SWING' CHECK (holding_style IN ('INTRADAY', 'SWING')),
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
                target_price_paise INTEGER,
                margin_reserved_paise INTEGER NOT NULL DEFAULT 0 CHECK (margin_reserved_paise >= 0),
                strategy_version TEXT,
                execution_managed INTEGER NOT NULL DEFAULT 0 CHECK (execution_managed IN (0, 1)),
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        position_columns = {row["name"] for row in connection.execute(
            "PRAGMA table_info(paper_derivative_positions)"
        ).fetchall()}
        migrations = {
            "holding_style": "ALTER TABLE paper_derivative_positions ADD COLUMN holding_style TEXT NOT NULL DEFAULT 'SWING'",
            "mark_updated_at": "ALTER TABLE paper_derivative_positions ADD COLUMN mark_updated_at TEXT",
            "target_price_paise": "ALTER TABLE paper_derivative_positions ADD COLUMN target_price_paise INTEGER",
            "execution_managed": "ALTER TABLE paper_derivative_positions ADD COLUMN execution_managed INTEGER NOT NULL DEFAULT 0",
        }
        for column, statement in migrations.items():
            if column not in position_columns:
                connection.execute(statement)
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
            CREATE TABLE IF NOT EXISTS paper_derivative_proposal_executions (
                proposal_id TEXT PRIMARY KEY,
                order_id INTEGER NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (order_id) REFERENCES paper_derivative_orders(id)
            )
        """)
    return get_derivative_account(db_path)


def get_derivative_account(db_path=DEFAULT_DB_PATH):
    """Compatibility view over the one shared Paper account; no F&O sub-account."""
    with _connect(db_path) as connection:
        columns = {row["name"] for row in connection.execute(
            "PRAGMA table_info(paper_account)"
        ).fetchall()}
        if not columns:
            return None
        row = connection.execute(
            "SELECT * FROM paper_account WHERE id=1"
        ).fetchone()
    if row is None:
        return None
    reserved = row["reserved_margin_paise"] if "reserved_margin_paise" in row.keys() else 0
    return {
        "initial_capital": row["initial_capital_paise"] / 100,
        "available_cash": row["available_cash_paise"] / 100,
        "reserved_margin": reserved / 100,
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
        existing = connection.execute("""
            SELECT holding_style, execution_managed
            FROM paper_derivative_positions
            WHERE contract_key=?
        """, (instrument.contract_key,)).fetchone()
        if existing is not None:
            if int(existing["execution_managed"]):
                raise ValueError(
                    "Execution-managed derivative positions must be updated through paper execution."
                )
            if existing["holding_style"] != instrument.holding_style:
                raise ValueError(
                    "Close and recreate the snapshot before changing holding style."
                )
        connection.execute("""
            INSERT INTO paper_derivative_positions (
                contract_key, symbol, exchange, instrument_kind, strategy, holding_style,
                underlying, expiry, strike, option_right, lot_size, lots,
                quantity, average_price_paise, stop_price_paise,
                margin_reserved_paise, strategy_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            instrument.kind, instrument.strategy, instrument.holding_style, str(instrument.underlying).upper(),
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


def ensure_derivative_safety_schema(db_path=DEFAULT_DB_PATH):
    with _connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_derivative_safety_controls (
                id INTEGER PRIMARY KEY CHECK (id=1),
                entries_halted INTEGER NOT NULL DEFAULT 0 CHECK (entries_halted IN (0,1)),
                reason TEXT,
                max_risk_fraction REAL NOT NULL DEFAULT 0.01,
                max_open_positions INTEGER NOT NULL DEFAULT 5,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            INSERT OR IGNORE INTO paper_derivative_safety_controls (id)
            VALUES (1)
        """)


def get_derivative_kill_switch(db_path=DEFAULT_DB_PATH):
    """Compatibility view of the global Paper entry kill switch."""
    ensure_derivative_safety_schema(db_path)
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT entries_halted, reason, updated_at FROM paper_safety_controls WHERE id=1"
        ).fetchone()
        limits = connection.execute(
            "SELECT max_risk_fraction, max_open_positions FROM paper_derivative_safety_controls WHERE id=1"
        ).fetchone()
    if row is None:
        raise RuntimeError("Shared Paper safety controls are not initialized.")
    return {
        "entries_halted": bool(row["entries_halted"]),
        "reason": row["reason"],
        "max_risk_fraction": float(limits["max_risk_fraction"]),
        "max_open_positions": int(limits["max_open_positions"]),
        "updated_at": row["updated_at"],
    }


def set_derivative_kill_switch(enabled, reason=None, db_path=DEFAULT_DB_PATH):
    """Set the global Paper entry kill switch for cash and derivatives together."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean.")
    reason = str(reason).strip() if reason is not None else None
    if enabled and not reason:
        reason = "Manually halted"
    if len(reason or "") > 250:
        raise ValueError("Kill-switch reason must be at most 250 characters.")
    ensure_derivative_safety_schema(db_path)
    with _connect(db_path) as connection:
        connection.execute("""
            INSERT INTO paper_safety_controls (id, entries_halted, reason)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                entries_halted=excluded.entries_halted,
                reason=excluded.reason,
                updated_at=CURRENT_TIMESTAMP
        """, (int(enabled), reason if enabled else None))
    return get_derivative_kill_switch(db_path)


def configure_derivative_risk_limits(
    *, max_risk_fraction=0.01, max_open_positions=5,
    db_path=DEFAULT_DB_PATH,
):
    fraction = Decimal(str(max_risk_fraction))
    if not fraction.is_finite() or not Decimal("0") < fraction <= Decimal("0.02"):
        raise ValueError("max_risk_fraction must be greater than 0 and at most 2%.")
    if isinstance(max_open_positions, bool) or not isinstance(max_open_positions, int) or not 1 <= max_open_positions <= 20:
        raise ValueError("max_open_positions must be an integer from 1 to 20.")
    ensure_derivative_safety_schema(db_path)
    with _connect(db_path) as connection:
        connection.execute("""
            UPDATE paper_derivative_safety_controls
            SET max_risk_fraction=?, max_open_positions=?,
                updated_at=CURRENT_TIMESTAMP
            WHERE id=1
        """, (float(fraction), max_open_positions))
    return get_derivative_kill_switch(db_path)



def update_derivative_daily_loss(
    *, trading_day, daily_pnl, loss_limit, db_path=DEFAULT_DB_PATH,
):
    """Persist an externally calculated daily net P&L and halt entries at its loss limit.

    The caller must calculate daily_pnl from a valid opening-equity baseline and
    fresh marks. This function deliberately does not infer daily P&L from entry
    prices, which would misstate overnight positions.
    """
    from datetime import date

    try:
        day = date.fromisoformat(str(trading_day))
    except (TypeError, ValueError):
        raise ValueError("trading_day must be an ISO date.") from None
    pnl_paise = _money_paise(abs(Decimal(str(daily_pnl))), "daily_pnl")
    if Decimal(str(daily_pnl)) < 0:
        pnl_paise = -pnl_paise
    limit_paise = _money_paise(loss_limit, "loss_limit")
    if limit_paise <= 0:
        raise ValueError("loss_limit must be greater than zero.")
    ensure_derivative_safety_schema(db_path)
    breached = pnl_paise <= -limit_paise
    with _connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_derivative_daily_risk (
                trading_day TEXT PRIMARY KEY,
                daily_pnl_paise INTEGER NOT NULL,
                loss_limit_paise INTEGER NOT NULL CHECK (loss_limit_paise > 0),
                breached INTEGER NOT NULL CHECK (breached IN (0,1)),
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            INSERT INTO paper_derivative_daily_risk
                (trading_day, daily_pnl_paise, loss_limit_paise, breached)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(trading_day) DO UPDATE SET
                daily_pnl_paise=excluded.daily_pnl_paise,
                loss_limit_paise=excluded.loss_limit_paise,
                breached=excluded.breached,
                updated_at=CURRENT_TIMESTAMP
        """, (day.isoformat(), pnl_paise, limit_paise, int(breached)))
        if breached:
            # Daily loss is a portfolio-wide control: cash and F&O entries
            # share paper_safety_controls, so halt both segments atomically.
            connection.execute("""
                UPDATE paper_safety_controls
                SET entries_halted=1,
                    reason=?,
                    updated_at=CURRENT_TIMESTAMP
                WHERE id=1
            """, (
                f"Daily loss limit breached (combined portfolio) on {day.isoformat()}: "
                f"{pnl_paise / 100:.2f} <= -{limit_paise / 100:.2f}",
            ))
    return {
        "trading_day": day.isoformat(),
        "daily_pnl": pnl_paise / 100,
        "loss_limit": limit_paise / 100,
        "breached": breached,
        "kill_switch": get_derivative_kill_switch(db_path),
    }


def get_derivative_daily_risk(trading_day, db_path=DEFAULT_DB_PATH):
    from datetime import date

    try:
        day = date.fromisoformat(str(trading_day))
    except (TypeError, ValueError):
        raise ValueError("trading_day must be an ISO date.") from None
    with _connect(db_path) as connection:
        table = connection.execute("""
            SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='paper_derivative_daily_risk'
        """).fetchone()
        if table is None:
            return None
        row = connection.execute("""
            SELECT * FROM paper_derivative_daily_risk WHERE trading_day=?
        """, (day.isoformat(),)).fetchone()
    if row is None:
        return None
    return {
        "trading_day": row["trading_day"],
        "daily_pnl": row["daily_pnl_paise"] / 100,
        "loss_limit": row["loss_limit_paise"] / 100,
        "breached": bool(row["breached"]),
        "updated_at": row["updated_at"],
    }
