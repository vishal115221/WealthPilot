
"""Risk-validated entry point for WealthPilot paper orders.

Risk validation and paper execution use the same SQLite transaction.
This module never places real broker orders.
"""

from decimal import Decimal
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from paper_trading.capital_reservations import active_reserved_paise
from paper_trading.ledger import (
    DEFAULT_DB_PATH,
    _connect,
)
from paper_trading.execution import (
    _execute_paper_order,
    get_paper_proposal_execution,
)
from paper_trading.daily_pnl_tracker import update_daily_pnl
from data.zerodha_quote_service import fetch_paper_position_quotes
from risk_manager.engine import evaluate_paper_trade
from config.capabilities import require_capability
from config.settings import settings
from trading_modes.operating_policy import EntryPath, authorize_new_entry
from trading_modes.runtime_settings import get_operating_mode
from trading_modes.trade_approval import (
    DEFAULT_DB_PATH as DEFAULT_APPROVAL_DB_PATH,
    get_approved_trade_proposal,
    mark_trade_proposal_executed,
)


def _execute_cash_paper_order(
    symbol,
    exchange,
    quantity,
    entry_price,
    stop_price,
    quote_client,
    fee_rate=0.001,
    db_path=DEFAULT_DB_PATH,
    now=None,
    max_entry_deviation_fraction=0.01,
    strategy="UNATTRIBUTED",
    capability_db_path=None,
    _entry_path=EntryPath.MANUAL,
    _explicit_user_action=False,
    _approval_verified=False,
    _proposal_id=None,
):
    """Validate and execute a paper BUY using tracker-derived daily P&L.

    The quote client must be authenticated and read-only.
    Today's opening equity baseline must already exist.

    Supports NSE cash-equity paper orders only.
    """

    # Read the configured mode at the trusted execution boundary. UI controls are
    # advisory only; this gate also blocks direct service calls in other modes.
    authorize_new_entry(
        mode=get_operating_mode(default=settings.operating_mode),
        entry_path=_entry_path,
        explicit_user_action=_explicit_user_action,
        approval_verified=_approval_verified,
    )

    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capability("trading.paper", **capability_kwargs)

    if quote_client is None:
        raise ValueError("A Zerodha quote client is required.")

    symbol = str(symbol).strip().upper()
    exchange = str(exchange).strip().upper()

    if not symbol or not exchange:
        raise ValueError("Symbol and exchange are required.")

    strategy = str(strategy).strip().upper()
    if strategy not in {"INTRADAY", "SWING", "UNATTRIBUTED"}:
        raise ValueError("Strategy must be INTRADAY, SWING or UNATTRIBUTED.")

    require_capability("segment.nse_cash", **capability_kwargs)
    if strategy == "INTRADAY":
        require_capability("strategy.intraday", **capability_kwargs)
    elif strategy == "SWING":
        require_capability("strategy.swing", **capability_kwargs)

    if exchange != "NSE":
        raise ValueError(
            "Only NSE cash-equity paper orders are supported."
        )

    # Validate the proposed simulated fill against a fresh quote for this instrument.
    try:
        proposed_entry = Decimal(str(entry_price))
        max_deviation = Decimal(str(max_entry_deviation_fraction))
    except (ArithmeticError, TypeError, ValueError):
        raise ValueError(
            "Entry price and quote deviation tolerance must be numeric."
        )

    if (
        not proposed_entry.is_finite()
        or proposed_entry <= 0
        or not max_deviation.is_finite()
        or max_deviation < 0
        or max_deviation > Decimal("0.05")
    ):
        raise ValueError(
            "Entry price must be positive and deviation tolerance "
            "must be between 0% and 5%."
        )

    order_quote = fetch_paper_position_quotes(
        quote_client,
        [{"symbol": symbol, "exchange": exchange}],
        now=now,
    )[f"{exchange}:{symbol}"]
    market_price = Decimal(str(order_quote["last_price"]))
    deviation = abs(proposed_entry - market_price) / market_price

    if deviation > max_deviation:
        raise ValueError(
            "Proposed entry price deviates from the fresh market quote "
            f"by {float(deviation) * 100:.2f}%; maximum allowed is "
            f"{float(max_deviation) * 100:.2f}%."
        )

    # Fetch portfolio market data before acquiring the database write lock.
    pnl_snapshot = update_daily_pnl(
        quote_client,
        now=now,
        db_path=db_path,
    )

    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")

        account = connection.execute("""
            SELECT *
            FROM paper_account
            WHERE id = 1
        """).fetchone()

        if account is None:
            raise RuntimeError(
                "Paper account is not initialized. "
                "Call initialize_ledger() first."
            )

        kill_switch = connection.execute("""
            SELECT entries_halted, reason
            FROM paper_safety_controls
            WHERE id = 1
        """).fetchone()
        if kill_switch is not None and bool(kill_switch["entries_halted"]):
            detail = f" Reason: {kill_switch['reason']}" if kill_switch["reason"] else ""
            raise RuntimeError("Paper entries are halted by the emergency kill switch." + detail)

        current_cash_paise = account["available_cash_paise"]

        position_rows = connection.execute("""
            SELECT symbol, exchange, quantity, average_price_paise,
                   stop_price_paise, strategy
            FROM paper_positions
            ORDER BY symbol, exchange
        """).fetchall()

        current_positions = tuple(
            sorted(
                (
                    str(row["symbol"]).upper(),
                    str(row["exchange"]).upper(),
                    int(row["quantity"]),
                    int(row["average_price_paise"]),
                )
                for row in position_rows
            )
        )

        unknown_stop_positions = [
            f"{row['exchange']}:{row['symbol']}"
            for row in position_rows
            if row["stop_price_paise"] is None
        ]
        if unknown_stop_positions:
            raise RuntimeError(
                "Cannot add a Paper position while existing positions have "
                "no saved stop-loss. Set stops first: "
                + ", ".join(unknown_stop_positions)
            )

        # Reject the order if the account changed after quotes were fetched.
        if current_cash_paise != pnl_snapshot["snapshot_cash_paise"]:
            raise RuntimeError(
                "Paper account changed after the P&L snapshot. "
                "Refresh P&L and retry the order."
            )

        if current_positions != pnl_snapshot["snapshot_positions"]:
            raise RuntimeError(
                "Paper positions changed after the P&L snapshot. "
                "Refresh P&L and retry the order."
            )

        reserved_paise = active_reserved_paise(connection, exclude_proposal_id=_proposal_id)
        available_cash = Decimal(max(0, current_cash_paise - reserved_paise)) / Decimal(100)

        if available_cash <= 0:
            raise ValueError("Insufficient paper trading cash.")

        existing_position = any(
            row["symbol"] == symbol
            and row["exchange"] == exchange
            for row in position_rows
        )

        effective_position_count = len(position_rows)

        if existing_position:
            effective_position_count -= 1

        # Cash and NFO positions share one Paper account. Apply the cash
        # position limit to the combined portfolio, not just NSE equities.
        derivative_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='paper_derivative_positions'"
        ).fetchone()
        if derivative_table is not None:
            effective_position_count += connection.execute(
                "SELECT COUNT(*) FROM paper_derivative_positions"
            ).fetchone()[0]

        risk_result = evaluate_paper_trade(
            capital=float(available_cash),
            entry_price=entry_price,
            stop_price=stop_price,
            quantity=quantity,
            daily_pnl=pnl_snapshot["daily_pnl"],
            open_positions_count=effective_position_count,
        )

        # Reuse this connection: execution does not start another transaction.
        execution_result = _execute_paper_order(
            symbol=symbol,
            exchange=exchange,
            side="BUY",
            quantity=risk_result["quantity"],
            price=entry_price,
            fee_rate=fee_rate,
            db_path=db_path,
            connection=connection,
            stop_price=stop_price,
            strategy=strategy,
            capability_db_path=capability_db_path,
            idempotency_key=_proposal_id,
        )

        if _proposal_id is not None:
            connection.execute(
                "UPDATE paper_capital_reservations SET status='CONSUMED',updated_at=CURRENT_TIMESTAMP WHERE proposal_id=? AND status='ACTIVE'",
                (_proposal_id,),
            )
        execution_result["risk_check"] = risk_result
        execution_result["stop_price"] = float(stop_price)
        execution_result["daily_pnl_snapshot"] = pnl_snapshot

    return execution_result

def execute_approved_paper_order(
    symbol,
    exchange,
    quantity,
    entry_price,
    stop_price,
    quote_client,
    fee_rate=0.001,
    db_path=DEFAULT_DB_PATH,
    now=None,
    max_entry_deviation_fraction=0.01,
    strategy="UNATTRIBUTED",
    capability_db_path=None,
    explicit_user_action=False,
):
    """Execute a direct MANUAL-mode cash paper BUY after explicit confirmation."""
    return _execute_cash_paper_order(
        symbol=symbol,
        exchange=exchange,
        quantity=quantity,
        entry_price=entry_price,
        stop_price=stop_price,
        quote_client=quote_client,
        fee_rate=fee_rate,
        db_path=db_path,
        now=now,
        max_entry_deviation_fraction=max_entry_deviation_fraction,
        strategy=strategy,
        capability_db_path=capability_db_path,
        _entry_path=EntryPath.MANUAL,
        _explicit_user_action=explicit_user_action,
    )



def execute_manual_cash_paper_sell(
    symbol, quantity, *, quote_client, db_path=DEFAULT_DB_PATH,
    now=None, capability_db_path=None, explicit_user_action=False,
):
    """Close/reduce an existing NSE cash Paper long; never opens a short."""
    if not explicit_user_action:
        raise ValueError("Explicit user confirmation is required for a Paper SELL.")
    require_capability("trading.paper", **(
        {} if capability_db_path is None else {"db_path": capability_db_path}
    ))
    if quote_client is None:
        raise ValueError("A read-only Zerodha quote client is required.")
    symbol = str(symbol or "").strip().upper()
    if not symbol:
        raise ValueError("A valid NSE symbol is required.")
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValueError("SELL quantity must be a positive integer.")
    quote = fetch_paper_position_quotes(
        quote_client, [{"symbol": symbol, "exchange": "NSE"}], now=now,
    )["NSE:" + symbol]
    price = Decimal(str(quote["last_price"]))
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        position = connection.execute(
            "SELECT quantity FROM paper_positions WHERE symbol=? AND exchange='NSE'",
            (symbol,),
        ).fetchone()
        if position is None:
            raise ValueError("No open NSE cash Paper position exists for this symbol.")
        if quantity > int(position["quantity"]):
            raise ValueError("SELL quantity cannot exceed the open Paper position; short selling is disabled.")
        result = _execute_paper_order(
            symbol=symbol, exchange="NSE", side="SELL", quantity=quantity,
            price=float(price), fee_rate=0.001, db_path=db_path,
            connection=connection, stop_price=None, strategy="UNATTRIBUTED",
            capability_db_path=capability_db_path,
        )
    result["quote_timestamp"] = quote["quote_timestamp"]
    return result


def execute_approved_proposal_paper_order(
    proposal_id,
    quote_client,
    *,
    fee_rate=0.001,
    db_path=DEFAULT_DB_PATH,
    approval_db_path=DEFAULT_APPROVAL_DB_PATH,
    now=None,
    max_entry_deviation_fraction=0.01,
    capability_db_path=None,
):
    """Execute an explicitly approved NSE cash proposal once in SEMI_AUTOMATED mode.

    The proposal is immutable and hash-verified. Only long NSE cash INTRADAY
    and SWING proposals are currently executable. Approval is synchronized
    after the ledger commits; the ledger's unique proposal key makes retries
    safe if the process stops between those two database commits.
    """
    authorize_new_entry(
        mode=settings.operating_mode,
        entry_path=EntryPath.APPROVAL,
        approval_verified=True,
    )
    approved = get_approved_trade_proposal(
        proposal_id,
        db_path=approval_db_path,
    )
    proposal = approved["proposal"]

    if proposal.get("market") != "NSE":
        raise ValueError("Only NSE proposals can be executed in this release.")
    if proposal.get("instrument_type") != "CASH":
        raise ValueError("Only NSE cash-equity proposals can be executed.")
    if proposal.get("direction") != "LONG":
        raise ValueError("Only LONG cash proposals can be executed.")
    horizon = proposal.get("horizon")
    if horizon not in {"INTRADAY", "SWING"}:
        raise ValueError("Only INTRADAY and SWING proposals can be executed.")
    if proposal.get("research_only") is not True:
        raise ValueError("Proposal is not marked research-only; execution blocked.")

    strategy = horizon

    # Prevent old scanner setups from being executed merely because the price
    # happens to remain near the old reference. Intraday proposals expire after
    # 20 minutes; daily swing research expires after 5 calendar days.
    try:
        proposal_as_of = datetime.fromisoformat(str(proposal["data_as_of"]))
    except (KeyError, TypeError, ValueError):
        raise ValueError("Proposal data timestamp is invalid; execution blocked.") from None
    if proposal_as_of.tzinfo is None:
        if horizon == "INTRADAY":
            raise ValueError("Intraday proposal timestamp must include a timezone.")
        proposal_as_of = proposal_as_of.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    current_time = now or datetime.now(ZoneInfo("Asia/Kolkata"))
    if not isinstance(current_time, datetime) or current_time.tzinfo is None:
        raise ValueError("Execution time must include a timezone.")
    proposal_age_seconds = (
        current_time.astimezone(timezone.utc)
        - proposal_as_of.astimezone(timezone.utc)
    ).total_seconds()
    maximum_age_seconds = 20 * 60 if horizon == "INTRADAY" else 5 * 24 * 60 * 60
    if proposal_age_seconds < -300 or proposal_age_seconds > maximum_age_seconds:
        raise RuntimeError(
            f"{horizon} proposal data is stale or future-dated; create a fresh proposal."
        )

    # If the ledger committed but the approval DB update was interrupted,
    # recover the exact prior order without requiring a second quote/risk pass
    # and without creating another position or fill.
    prior_execution = get_paper_proposal_execution(
        proposal_id,
        db_path=db_path,
    )
    if prior_execution is not None:
        if (
            approved["execution_status"] == "EXECUTED"
            and approved["execution_order_id"] != int(prior_execution["order_id"])
        ):
            raise RuntimeError(
                "Approval record and paper ledger reference different orders; "
                "manual reconciliation is required."
            )
        status = mark_trade_proposal_executed(
            proposal_id,
            int(prior_execution["order_id"]),
            db_path=approval_db_path,
        )
        prior_execution["proposal_id"] = proposal_id
        prior_execution["proposal_execution_status"] = status["execution_status"]
        return prior_execution
    if approved["execution_status"] == "EXECUTED":
        raise RuntimeError(
            "Approval is marked executed but no matching paper ledger order exists; "
            "manual reconciliation is required. No new order was created."
        )

    execution = _execute_cash_paper_order(
        symbol=proposal["symbol"],
        exchange="NSE",
        quantity=proposal["quantity"],
        entry_price=proposal["entry"],
        stop_price=proposal["stop_loss"],
        quote_client=quote_client,
        fee_rate=fee_rate,
        db_path=db_path,
        now=now,
        max_entry_deviation_fraction=max_entry_deviation_fraction,
        strategy=strategy,
        capability_db_path=capability_db_path,
        _entry_path=EntryPath.APPROVAL,
        _approval_verified=True,
        _proposal_id=proposal_id,
    )
    status = mark_trade_proposal_executed(
        proposal_id,
        int(execution["order_id"]),
        db_path=approval_db_path,
    )
    execution["proposal_id"] = proposal_id
    execution["proposal_execution_status"] = status["execution_status"]
    return execution

