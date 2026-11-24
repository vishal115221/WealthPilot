"""Mark-to-market and strategy-attributed F&O reporting with shared portfolio risk.

Marks are supplied by the caller from a validated market-data snapshot. This
module performs no network or broker calls and never changes cash/margin.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from paper_trading.ledger import DEFAULT_DB_PATH, _connect
from paper_trading.instrument_models import PaperInstrument


def _paise(value, name):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{name} must be numeric.") from None
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f"{name} must be finite and positive.")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def mark_derivative_position(
    instrument: PaperInstrument, *, mark_price, quote_timestamp,
    now, max_quote_age_seconds=10, db_path=DEFAULT_DB_PATH,
):
    """Update one open contract's mark from a fresh timestamped price snapshot."""
    if not isinstance(instrument, PaperInstrument) or instrument.kind == "CASH":
        raise ValueError("A validated NFO futures/options instrument is required.")
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    if not isinstance(max_quote_age_seconds, int) or max_quote_age_seconds < 0:
        raise ValueError("max_quote_age_seconds must be a non-negative integer.")
    try:
        timestamp = datetime.fromisoformat(
            str(quote_timestamp).replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        raise ValueError("Quote timestamp is missing or invalid.") from None
    if timestamp.tzinfo is None:
        raise ValueError("Quote timestamp must include a timezone.")
    age = (
        now.astimezone(timezone.utc) - timestamp.astimezone(timezone.utc)
    ).total_seconds()
    if age < -2 or age > max_quote_age_seconds:
        raise ValueError("Derivative mark quote is stale or from the future.")
    mark_paise = _paise(instrument.validate_price(mark_price), "mark_price")
    with _connect(db_path) as connection:
        cursor = connection.execute("""
            UPDATE paper_derivative_positions
            SET mark_price_paise=?, mark_updated_at=?,
                updated_at=CURRENT_TIMESTAMP
            WHERE contract_key=?
        """, (
            mark_paise, timestamp.astimezone(timezone.utc).isoformat(),
            instrument.contract_key,
        ))
        if cursor.rowcount != 1:
            raise ValueError("No open derivative position exists for this contract.")
    return {"contract_key": instrument.contract_key, "mark_price": mark_paise / 100}


def get_derivative_performance(*, db_path=DEFAULT_DB_PATH):
    """Return realized and open mark-to-market performance by strategy/version.

    Profit factor and win rate use closed SELL fills only. Open positions are
    reported separately and never counted as wins or losses.
    """
    with _connect(db_path) as connection:
        account = connection.execute(
            "SELECT * FROM paper_account WHERE id=1"
        ).fetchone()
        if account is None:
            return {"available": False, "strategies": {}, "open_positions": []}
        positions = connection.execute("""
            SELECT * FROM paper_derivative_positions ORDER BY contract_key
        """).fetchall()
        closed = connection.execute("""
            SELECT strategy, COALESCE(strategy_version, 'UNVERSIONED') AS strategy_version,
                   realized_pnl_paise, fees_paise
            FROM paper_derivative_trades
            WHERE side='SELL'
        """).fetchall()

    open_rows = []
    open_unrealized_total = 0
    by_strategy = {}
    for row in positions:
        kind = row["instrument_kind"]
        mark = row["mark_price_paise"]
        average = int(row["average_price_paise"])
        quantity = int(row["quantity"])
        if mark is None:
            unrealized = None
        elif kind == "OPTION":
            unrealized = (int(mark) - average) * quantity
        else:
            # Long futures are marked to the supplied futures contract price.
            unrealized = (int(mark) - average) * quantity
        if unrealized is not None:
            open_unrealized_total += unrealized
        open_rows.append({
            "contract_key": row["contract_key"],
            "strategy": row["strategy"],
            "strategy_version": row["strategy_version"] or "UNVERSIONED",
            "kind": kind,
            "lots": int(row["lots"]),
            "quantity": quantity,
            "average_price": average / 100,
            "mark_price": None if mark is None else int(mark) / 100,
            "unrealized_pnl": None if unrealized is None else unrealized / 100,
            "mark_status": "UNMARKED" if mark is None else "MARKED",
        })

    for row in closed:
        key = (row["strategy"], row["strategy_version"] or "UNVERSIONED")
        bucket = by_strategy.setdefault(key, {
            "closed_fills": 0, "wins": 0, "losses": 0,
            "realized_pnl_paise": 0, "gross_profit_paise": 0,
            "gross_loss_paise": 0,
        })
        pnl = int(row["realized_pnl_paise"])
        bucket["closed_fills"] += 1
        bucket["wins"] += int(pnl > 0)
        bucket["losses"] += int(pnl < 0)
        bucket["realized_pnl_paise"] += pnl
        if pnl > 0:
            bucket["gross_profit_paise"] += pnl
        elif pnl < 0:
            bucket["gross_loss_paise"] += abs(pnl)

    strategies = {}
    for (strategy, version), bucket in by_strategy.items():
        count = bucket["closed_fills"]
        gross_loss = bucket["gross_loss_paise"]
        strategies.setdefault(strategy, {})[version] = {
            "closed_fills": count,
            "wins": bucket["wins"],
            "losses": bucket["losses"],
            "win_rate_pct": round(bucket["wins"] / count * 100, 2) if count else None,
            "realized_pnl": bucket["realized_pnl_paise"] / 100,
            "profit_factor": (
                bucket["gross_profit_paise"] / gross_loss
                if gross_loss else (
                    float("inf") if bucket["gross_profit_paise"] else None
                )
            ),
        }

    return {
        "available": True,
        "account": {
            "initial_capital": account["initial_capital_paise"] / 100,
            "available_cash": account["available_cash_paise"] / 100,
            "reserved_margin": account["reserved_margin_paise"] / 100,
            "realized_pnl": account["realized_pnl_paise"] / 100,
        },
        "strategies": strategies,
        "open_positions": open_rows,
        "open_unrealized_pnl": open_unrealized_total / 100,
        "unmarked_position_count": sum(
            item["mark_status"] == "UNMARKED" for item in open_rows
        ),
        "note": "Unrealized P&L excludes fees not yet charged on exit; unmarked positions are excluded from the unrealized total.",
    }



def _derivative_equity_paise(account, positions, cash_positions, now, max_mark_age_seconds):
    """Calculate shared cash + cash-equity + derivative portfolio equity."""
    equity = int(account["available_cash_paise"]) + int(account["reserved_margin_paise"])
    unmarked, stale = [], []
    for row in cash_positions:
        mark = row["mark_price_paise"]
        mark_at = row["mark_updated_at"]
        key = f'{row["exchange"]}:{row["symbol"]}'
        if mark is None or not mark_at:
            unmarked.append(key)
            continue
        timestamp = datetime.fromisoformat(str(mark_at).replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            stale.append(key)
            continue
        age = (now.astimezone(timezone.utc) - timestamp.astimezone(timezone.utc)).total_seconds()
        if age < -2 or age > 120:
            stale.append(key)
            continue
        equity += int(mark) * int(float(row["quantity"]))
    for row in positions:
        mark = row["mark_price_paise"]
        mark_at = row["mark_updated_at"]
        key = row["contract_key"]
        if mark is None or not mark_at:
            unmarked.append(key)
            continue
        timestamp = datetime.fromisoformat(str(mark_at).replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            stale.append(key)
            continue
        age = (now.astimezone(timezone.utc) - timestamp.astimezone(timezone.utc)).total_seconds()
        if age < -2 or age > max_mark_age_seconds:
            stale.append(key)
            continue
        quantity = int(row["quantity"])
        if row["instrument_kind"] == "OPTION":
            equity += int(mark) * quantity
        else:
            equity += (int(mark) - int(row["average_price_paise"])) * quantity
    if unmarked or stale:
        raise ValueError(
            "Combined portfolio equity cannot be calculated safely; "
            f"unmarked={unmarked}, stale={stale}."
        )
    return equity


def capture_derivative_daily_baseline(
    *, trading_day, now, db_path=DEFAULT_DB_PATH,
    max_mark_age_seconds=10,
):
    """Capture shared-portfolio start-of-day equity; every open cash/F&O position must have a fresh mark."""
    from datetime import date
    from paper_trading.derivative_ledger import ensure_derivative_safety_schema

    try:
        day = date.fromisoformat(str(trading_day)).isoformat()
    except (TypeError, ValueError):
        raise ValueError("trading_day must be an ISO date.") from None
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be timezone-aware.")
    if now.date().isoformat() != day:
        raise ValueError("now and trading_day must refer to the same local calendar date.")
    if not isinstance(max_mark_age_seconds, int) or max_mark_age_seconds < 0:
        raise ValueError("max_mark_age_seconds must be non-negative.")
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        account = connection.execute(
            "SELECT * FROM paper_account WHERE id=1"
        ).fetchone()
        if account is None:
            raise RuntimeError("Derivative paper account is not initialized.")
        positions = connection.execute(
            "SELECT * FROM paper_derivative_positions"
        ).fetchall()
        cash_positions = connection.execute(
            "SELECT * FROM paper_positions WHERE quantity > 0"
        ).fetchall()
        equity = _derivative_equity_paise(
            account, positions, cash_positions, now, max_mark_age_seconds
        )
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_derivative_daily_baselines (
                trading_day TEXT PRIMARY KEY,
                opening_equity_paise INTEGER NOT NULL,
                captured_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            INSERT INTO paper_derivative_daily_baselines
                (trading_day, opening_equity_paise, captured_at)
            VALUES (?, ?, ?)
        """, (day, equity, now.astimezone(timezone.utc).isoformat()))
    return {"trading_day": day, "opening_equity": equity / 100}


def update_derivative_daily_pnl_from_marks(
    *, trading_day, now, loss_limit, db_path=DEFAULT_DB_PATH,
    max_mark_age_seconds=10,
):
    """Calculate combined cash-equity/F&O daily P&L from fresh position marks.

    Fails closed if no opening baseline exists or any open contract lacks a
    sufficiently fresh mark. A breached loss limit halts new derivative entries.
    """
    from datetime import date
    from paper_trading.derivative_ledger import update_derivative_daily_loss

    try:
        day = date.fromisoformat(str(trading_day)).isoformat()
    except (TypeError, ValueError):
        raise ValueError("trading_day must be an ISO date.") from None
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be timezone-aware.")
    if now.date().isoformat() != day:
        raise ValueError("now and trading_day must refer to the same local calendar date.")
    with _connect(db_path) as connection:
        # A new derivative ledger may not have captured its first baseline yet.
        # Create the table so callers receive the explicit fail-closed error below.
        connection.execute("""
            CREATE TABLE IF NOT EXISTS paper_derivative_daily_baselines (
                trading_day TEXT PRIMARY KEY,
                opening_equity_paise INTEGER NOT NULL,
                captured_at TEXT NOT NULL
            )
        """)
        baseline = connection.execute("""
            SELECT opening_equity_paise FROM paper_derivative_daily_baselines
            WHERE trading_day=?
        """, (day,)).fetchone()
        account = connection.execute(
            "SELECT * FROM paper_account WHERE id=1"
        ).fetchone()
        positions = connection.execute(
            "SELECT * FROM paper_derivative_positions"
        ).fetchall()
        cash_positions = connection.execute(
            "SELECT * FROM paper_positions WHERE quantity > 0"
        ).fetchall()
    if baseline is None:
        raise RuntimeError("Derivative daily opening baseline is unavailable.")
    if account is None:
        raise RuntimeError("Derivative paper account is not initialized.")
    current_equity = _derivative_equity_paise(
        account, positions, cash_positions, now, max_mark_age_seconds
    )
    daily_pnl = (current_equity - int(baseline["opening_equity_paise"])) / 100
    result = update_derivative_daily_loss(
        trading_day=day, daily_pnl=daily_pnl, loss_limit=loss_limit,
        db_path=db_path,
    )
    result.update({
        "opening_equity": int(baseline["opening_equity_paise"]) / 100,
        "current_equity": current_equity / 100,
    })
    return result
