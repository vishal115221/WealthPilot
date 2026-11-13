
"""Daily P&L tracking for the WealthPilot paper portfolio.

NSE cash-equity v1. This module is read-only with respect to Zerodha:
it uses an injected quote client and never places broker orders.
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


IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc
NSE_OPEN = time(9, 15)
BASELINE_CUTOFF = time(9, 16)


def _market_time(now=None):
    """Return an aware NSE-local timestamp."""
    if now is None:
        return datetime.now(IST)

    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")

    return now.astimezone(IST)


def _trading_day(now):
    if now.weekday() >= 5:
        raise ValueError("NSE is closed on weekends.")

    return now.date().isoformat()


def _utc_sql_timestamp(value):
    """Format an aware timestamp as SQLite's UTC timestamp format."""
    return (
        value.astimezone(UTC)
        .replace(tzinfo=None, microsecond=0)
        .strftime("%Y-%m-%d %H:%M:%S")
    )


def _ensure_daily_pnl_schema(connection):
    """Create or safely upgrade the daily P&L table."""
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


def _portfolio_equity_paise(client, positions, available_cash, now):
    """Calculate cash plus current market value of open NSE positions."""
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
    """Capture opening equity once, shortly after the NSE open.

    This must be run by a scheduler near 09:15 IST. It deliberately
    refuses to create a baseline later in the session.
    """

    current_time = _market_time(now)

    if current_time.weekday() >= 5:
        raise ValueError("Cannot capture an NSE baseline on a weekend.")

    if not (NSE_OPEN <= current_time.time() <= BASELINE_CUTOFF):
        raise RuntimeError(
            "Opening baseline can only be captured between "
            "09:15 and 09:16 IST."
        )

    trading_day = _trading_day(current_time)
    account = get_account(db_path)

    if account is None:
        raise RuntimeError("Paper account is not initialized.")

    positions = get_paper_positions(db_path)

    equity_paise = _portfolio_equity_paise(
        client,
        positions,
        account["available_cash"],
        current_time,
    )

    baseline_at = _utc_sql_timestamp(current_time)

    with _connect(db_path) as connection:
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

        connection.execute("""
            INSERT INTO paper_daily_pnl (
                trading_day,
                opening_equity_paise,
                realized_pnl_paise,
                unrealized_pnl_paise,
                baseline_at
            )
            VALUES (?, ?, 0, 0, ?)
        """, (
            trading_day,
            equity_paise,
            baseline_at,
        ))

    return {
        "trading_day": trading_day,
        "opening_equity": equity_paise / 100,
        "baseline_at": baseline_at,
    }


def update_daily_pnl(
    client,
    *,
    now=None,
    db_path=DEFAULT_DB_PATH,
):
    """Update today's equity-based P&L using fresh NSE quotes.

    Daily P&L = current equity - opening equity.
    Realized P&L = SELL trade P&L since the baseline timestamp.
    The remaining component is the mark-to-market contribution.
    """

    current_time = _market_time(now)
    trading_day = _trading_day(current_time)

    account = get_account(db_path)
    if account is None:
        raise RuntimeError("Paper account is not initialized.")

    positions = get_paper_positions(db_path)

    current_equity_paise = _portfolio_equity_paise(
        client,
        positions,
        account["available_cash"],
        current_time,
    )

    with _connect(db_path) as connection:
        _ensure_daily_pnl_schema(connection)

        baseline = connection.execute("""
            SELECT opening_equity_paise, baseline_at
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
        "updated_at": current_timestamp,
    }
