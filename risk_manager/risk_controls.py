"""Backward-compatible interface for the central risk engine."""

from risk_manager.engine import (
    MAX_CONCURRENT_POSITIONS,
    evaluate_paper_trade,
)


def validate_paper_trade(
    capital,
    entry_price,
    stop_price,
    quantity,
    daily_pnl=0,
    open_positions_count=0,
    risk_fraction=None,
    daily_loss_fraction=None,
    max_open_positions=MAX_CONCURRENT_POSITIONS,
):
    """Validate a long Paper cash-equity trade via the central risk engine."""
    return evaluate_paper_trade(
        capital=capital,
        entry_price=entry_price,
        stop_price=stop_price,
        quantity=quantity,
        daily_pnl=daily_pnl,
        open_positions_count=open_positions_count,
        risk_fraction=risk_fraction,
        daily_loss_fraction=daily_loss_fraction,
        max_open_positions=max_open_positions,
    )
