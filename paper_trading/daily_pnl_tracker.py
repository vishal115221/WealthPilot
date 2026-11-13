
"""Daily P&L tracking for the WealthPilot paper portfolio.

NSE cash-equity v1. Read-only with respect to Zerodha.
"""

from datetime import datetime, time, timezone
from math import isfinite
from zoneinfo import ZoneInfo

from paper_trading.ledger import (
    DEFAULT_DB_PATH,
    _connect,
    _to_paise,
    get_account,
)
from paper_trading.execution import get_paper_positions
from data.zerodha_quote_service import fetch_paper_position_quotes
from data.market_calendar import is_trading_day


IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc
NSE_OPEN = time(9, 15)
BASELINE_CUTOFF = time(9, 16)
NSE_CLOSE = time(15, 30)


def _market_time(now=None):
    if now is None:
        return datetime.now(IST)

    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")

    return now.astimezone(IST)


def _trading_day(now):
    trading_date = now.date()

    if trading_date.weekday() >= 5:
        raise ValueError("NSE is closed on weekends.")

    if not is_trading_day("NSE", trading_date):
        raise ValueError(
            f"NSE is closed on {trading_date.isoformat()} according to its "
            "exchange calendar."
        )

    return trading_date.isoformat()


def _utc_sql_timestamp(value):
    return (
        value.astimezone(UTC)
        .replace(tzinfo=None, microsecond=0)
        .strftime("%Y-%m-%d %H:%M:%S")
    )


def _ensure_daily_pnl_schema(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS paper_daily_pnl (
            trading_day TEXT PRIMARY KEY,
            opening_equity_paise INTEGER NOT NULL,
            realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
            unrealized_pnl_paise INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)

    columns = {
        row["name"]
        for row in connection.execute(
            "PRAGMA table_info(paper_daily_pnl)"
        ).fetchall()
    }

    if "baseline_at" not in columns:
        connection.execute("""
            ALTER TABLE paper_daily_pnl
            ADD COLUMN baseline_at TEXT
        """)

    if "baseline_type" not in columns:
        connection.execute("""
            ALTER TABLE paper_daily_pnl
            ADD COLUMN baseline_type TEXT
        """)


def _position_snapshot(positions):
    """Return a stable representation of the positions."""
    return tuple(
        sorted(
            (
                str(position["symbol"]).upper(),
                str(position["exchange"]).upper(),
                int(position["quantity"]),
                _to_paise(position["average_price"]),
            )
            for position in positions
        )
    )


def _read_ledger_snapshot(connection):
    """Read cash and positions from one consistent SQLite snapshot."""
    account = connection.execute("""
        SELECT available_cash_paise
        FROM paper_account
        WHERE id = 1
    """).fetchone()

    if account is None:
        raise RuntimeError("Paper account is not initialized.")

    rows = connection.execute("""
        SELECT symbol, exchange, quantity, average_price_paise
        FROM paper_positions
        ORDER BY symbol, exchange
    """).fetchall()

    positions = tuple(
        (
            str(row["symbol"]).upper(),
            str(row["exchange"]).upper(),
            int(row["quantity"]),
            int(row["average_price_paise"]),
        )
        for row in rows
    )

    return int(account["available_cash_paise"]), positions


def _portfolio_equity_paise(client, positions, available_cash, now):
    quotes = fetch_paper_position_quotes(
        client,
        positions,
        now=now,
    )

    market_value_paise = 0

    for position in positions:
        instrument = (
            f'{position["exchange"].upper()}:'
            f'{position["symbol"].upper()}'
        )
        quote = quotes[instrument]

        quantity = float(position["quantity"])

        if not isfinite(quantity) or quantity <= 0:
            raise RuntimeError(
                f"Invalid paper position quantity for {instrument}."
            )

        quantity_int = int(quantity)

        if quantity_int != quantity:
            raise RuntimeError(
                f"Fractional quantity found for {instrument}."
            )

        market_value_paise += (
            _to_paise(quote["last_price"]) * quantity_int
        )

    return _to_paise(available_cash) + market_value_paise


def capture_opening_baseline(
    client,
    *,
    now=None,
    db_path=DEFAULT_DB_PATH,
):
    """Capture an opening or safe delayed baseline during NSE regular hours.

    A delayed baseline is allowed only when no paper trade has been executed
    since the regular session opened. Its P&L starts at the delayed snapshot
    time and must not be presented as full-session P&L.
    """

    current_time = _market_time(now)

    if current_time.weekday() >= 5:
        raise ValueError("Cannot capture an NSE baseline on a weekend.")

    if not (NSE_OPEN <= current_time.time() <= NSE_CLOSE):
        raise RuntimeError(
            "Baseline capture is only allowed during NSE regular hours "
            "(09:15–15:30 IST)."
        )

    baseline_type = (
        "OPENING"
        if current_time.time() <= BASELINE_CUTOFF
        else "DELAYED"
    )

    trading_day = _trading_day(current_time)

    # Reject an unsafe delayed baseline before requesting quotes. This check
    # gives a clear reason even when an existing position has no usable quote.
    session_open = datetime.combine(
        current_time.date(), NSE_OPEN, tzinfo=IST
    )
    session_open_utc = _utc_sql_timestamp(session_open)
    baseline_at = _utc_sql_timestamp(current_time)

    if baseline_type == "DELAYED":
        with _connect(db_path) as read_connection:
            prior_trades = read_connection.execute("""
                SELECT COUNT(*) AS trade_count
                FROM paper_trades
                WHERE executed_at >= ?
                  AND executed_at <= ?
            """, (session_open_utc, baseline_at)).fetchone()["trade_count"]

        if prior_trades:
            raise RuntimeError(
                "Cannot create a baseline because paper trades already "
                "occurred earlier today. The opening equity cannot be "
                "reconstructed safely; paper entries remain blocked today."
            )

    account = get_account(db_path)

    if account is None:
        raise RuntimeError("Paper account is not initialized.")

    positions = get_paper_positions(db_path)
    snapshot_cash_paise = _to_paise(account["available_cash"])
    snapshot_positions = _position_snapshot(positions)

    equity_paise = _portfolio_equity_paise(
        client,
        positions,
        account["available_cash"],
        current_time,
    )

    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        _ensure_daily_pnl_schema(connection)

        existing = connection.execute("""
            SELECT trading_day
            FROM paper_daily_pnl
            WHERE trading_day = ?
        """, (trading_day,)).fetchone()

        if existing is not None:
            raise RuntimeError(
                f"Opening baseline already exists for {trading_day}."
            )

        # Quotes were fetched outside the write lock. Confirm that the ledger
        # still matches the exact account state used for the equity snapshot.
        current_cash_paise, current_positions = _read_ledger_snapshot(
            connection
        )

        if (
            current_cash_paise != snapshot_cash_paise
            or current_positions != snapshot_positions
        ):
            raise RuntimeError(
                "Paper account changed while baseline quotes were being "
                "fetched. No baseline was saved; retry the capture."
            )

        # A baseline created after the opening window is valid only if no
        # paper trades occurred earlier in this session. Check this while
        # holding the write lock so an order cannot slip between the check
        # and baseline insertion.
        prior_trades = connection.execute("""
            SELECT COUNT(*) AS trade_count
            FROM paper_trades
            WHERE executed_at >= ?
              AND executed_at <= ?
        """, (session_open_utc, baseline_at)).fetchone()["trade_count"]

        if prior_trades:
            raise RuntimeError(
                "Cannot create a baseline because paper trades already "
                "occurred earlier today. The opening equity cannot be "
                "reconstructed safely; paper entries remain blocked today."
            )

        connection.execute("""
            INSERT INTO paper_daily_pnl (
                trading_day,
                opening_equity_paise,
                realized_pnl_paise,
                unrealized_pnl_paise,
                baseline_at,
                baseline_type
            )
            VALUES (?, ?, 0, 0, ?, ?)
        """, (
            trading_day,
            equity_paise,
            baseline_at,
            baseline_type,
        ))

    return {
        "trading_day": trading_day,
        "opening_equity": equity_paise / 100,
        "baseline_at": baseline_at,
        "baseline_type": baseline_type,
    }


def update_daily_pnl(
    client,
    *,
    now=None,
    db_path=DEFAULT_DB_PATH,
):
    """Update daily equity-based P&L using fresh NSE quotes."""

    current_time = _market_time(now)
    trading_day = _trading_day(current_time)

    account = get_account(db_path)

    if account is None:
        raise RuntimeError("Paper account is not initialized.")

    positions = get_paper_positions(db_path)

    # Preserve the exact account state used by this P&L calculation.
    snapshot_cash_paise = _to_paise(account["available_cash"])
    snapshot_positions = _position_snapshot(positions)

    current_equity_paise = _portfolio_equity_paise(
        client,
        positions,
        account["available_cash"],
        current_time,
    )

    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        _ensure_daily_pnl_schema(connection)

        baseline = connection.execute("""
            SELECT opening_equity_paise, baseline_at, baseline_type
            FROM paper_daily_pnl
            WHERE trading_day = ?
        """, (trading_day,)).fetchone()

        if baseline is None or not baseline["baseline_at"]:
            raise RuntimeError(
                "Opening equity baseline is unavailable for today. "
                "Daily P&L cannot be calculated safely."
            )

        opening_equity_paise = baseline["opening_equity_paise"]
        baseline_at = baseline["baseline_at"]
        baseline_type = baseline["baseline_type"] or "UNKNOWN"
        current_timestamp = _utc_sql_timestamp(current_time)

        realized_row = connection.execute("""
            SELECT COALESCE(SUM(realized_pnl_paise), 0) AS realized
            FROM paper_trades
            WHERE side = 'SELL'
              AND executed_at >= ?
              AND executed_at <= ?
        """, (
            baseline_at,
            current_timestamp,
        )).fetchone()

        realized_pnl_paise = int(realized_row["realized"])

        daily_pnl_paise = (
            current_equity_paise - opening_equity_paise
        )

        mark_to_market_component_paise = (
            daily_pnl_paise - realized_pnl_paise
        )

        connection.execute("""
            UPDATE paper_daily_pnl
            SET realized_pnl_paise = ?,
                unrealized_pnl_paise = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE trading_day = ?
        """, (
            realized_pnl_paise,
            mark_to_market_component_paise,
            trading_day,
        ))

    return {
        "trading_day": trading_day,
        "opening_equity": opening_equity_paise / 100,
        "current_equity": current_equity_paise / 100,
        "daily_pnl": daily_pnl_paise / 100,
        "realized_pnl": realized_pnl_paise / 100,
        "unrealized_and_mark_to_market_pnl": (
            mark_to_market_component_paise / 100
        ),
        "baseline_at": baseline_at,
        "baseline_type": baseline_type,
        "updated_at": current_timestamp,
        "snapshot_cash_paise": snapshot_cash_paise,
        "snapshot_positions": snapshot_positions,
    }
