
"""Risk-validated entry point for WealthPilot paper orders."""

from decimal import Decimal

from paper_trading.ledger import (
    DEFAULT_DB_PATH,
    get_account,
)
from paper_trading.execution import (
    execute_paper_order,
    get_paper_positions,
)
from risk_manager.risk_controls import validate_paper_trade


def execute_approved_paper_order(
    symbol,
    exchange,
    quantity,
    entry_price,
    stop_price,
    daily_pnl,
    fee_rate=0.001,
    db_path=DEFAULT_DB_PATH,
):
    """Validate a proposed BUY order before paper execution.

    daily_pnl must be today's total realized plus unrealized P&L.
    It must be supplied by a reliable daily P&L tracker.

    This function currently supports long Indian cash-equity orders.
    """

    account = get_account(db_path)

    if account is None:
        raise RuntimeError(
            "Paper account is not initialized. "
            "Call initialize_ledger() first."
        )

    positions = get_paper_positions(db_path)

    symbol = str(symbol).strip().upper()
    exchange = str(exchange).strip().upper()

    if not symbol or not exchange:
        raise ValueError("Symbol and exchange are required.")

    # Adding to an existing position does not create a new position.
    existing_position = any(
        position["symbol"] == symbol
        and position["exchange"] == exchange
        for position in positions
    )

    effective_position_count = len(positions)

    if existing_position:
        effective_position_count -= 1

    available_cash = Decimal(str(account["available_cash"]))

    if available_cash <= 0:
        raise ValueError("Insufficient paper trading cash.")

    risk_result = validate_paper_trade(
        capital=float(available_cash),
        entry_price=entry_price,
        stop_price=stop_price,
        quantity=quantity,
        daily_pnl=daily_pnl,
        open_positions_count=effective_position_count,
    )

    # Execute only after all risk checks pass.
    execution_result = execute_paper_order(
        symbol=symbol,
        exchange=exchange,
        side="BUY",
        quantity=risk_result["quantity"],
        price=entry_price,
        fee_rate=fee_rate,
        db_path=db_path,
    )

    execution_result["risk_check"] = risk_result
    execution_result["stop_price"] = float(stop_price)

    return execution_result
