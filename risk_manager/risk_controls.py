
"""Pre-trade risk controls for WealthPilot paper trading."""

from decimal import Decimal, InvalidOperation

from config.settings import settings
from risk_manager.position_sizing import calculate_quantity


MAX_CONCURRENT_POSITIONS = 3


def _decimal_value(value, field_name):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field_name} must be a valid number.")

    if not result.is_finite():
        raise ValueError(f"{field_name} must be finite.")

    return result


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
    """Validate a proposed long paper trade against risk limits.

    daily_pnl should represent the account's total P&L for the
    current trading day, including realized and unrealized P&L.
    """

    capital = _decimal_value(capital, "capital")
    entry_price = _decimal_value(entry_price, "entry_price")
    stop_price = _decimal_value(stop_price, "stop_price")
    quantity_value = _decimal_value(quantity, "quantity")
    daily_pnl = _decimal_value(daily_pnl, "daily_pnl")

    if capital <= 0:
        raise ValueError("Capital must be positive.")

    if entry_price <= 0 or stop_price <= 0:
        raise ValueError("Entry and stop prices must be positive.")

    if stop_price >= entry_price:
        raise ValueError("Stop price must be below entry price.")

    if quantity_value <= 0 or quantity_value != quantity_value.to_integral_value():
        raise ValueError("Quantity must be a positive whole number.")

    if isinstance(open_positions_count, bool) or not isinstance(
        open_positions_count, int
    ) or open_positions_count < 0:
        raise ValueError("open_positions_count must be a non-negative integer.")

    if isinstance(max_open_positions, bool) or not isinstance(
        max_open_positions, int
    ) or max_open_positions <= 0:
        raise ValueError("max_open_positions must be a positive integer.")

    risk_fraction = (
        settings.risk_per_trade
        if risk_fraction is None
        else risk_fraction
    )

    daily_loss_fraction = (
        settings.max_daily_loss
        if daily_loss_fraction is None
        else daily_loss_fraction
    )

    risk_fraction = _decimal_value(risk_fraction, "risk_fraction")
    daily_loss_fraction = _decimal_value(
        daily_loss_fraction, "daily_loss_fraction"
    )

    if not Decimal("0") < risk_fraction <= Decimal("0.02"):
        raise ValueError("risk_fraction must be greater than 0 and at most 2%.")

    if not Decimal("0") < daily_loss_fraction <= Decimal("0.05"):
        raise ValueError(
            "daily_loss_fraction must be greater than 0 and at most 5%."
        )

    if open_positions_count >= max_open_positions:
        raise ValueError("Maximum concurrent positions reached.")

    max_quantity = calculate_quantity(
        capital=float(capital),
        entry_price=float(entry_price),
        stop_price=float(stop_price),
        risk_fraction=float(risk_fraction),
    )

    requested_quantity = int(quantity_value)

    if requested_quantity > max_quantity:
        raise ValueError(
            f"Quantity exceeds risk limit. "
            f"Maximum allowed quantity: {max_quantity}."
        )

    risk_per_share = entry_price - stop_price
    estimated_trade_risk = risk_per_share * requested_quantity

    daily_loss_limit = capital * daily_loss_fraction

    if daily_pnl <= -daily_loss_limit:
        raise ValueError("Maximum daily loss limit reached.")

    projected_daily_pnl = daily_pnl - estimated_trade_risk

    if projected_daily_pnl < -daily_loss_limit:
        raise ValueError(
            "Trade could exceed the remaining daily loss limit."
        )

    return {
        "approved": True,
        "quantity": requested_quantity,
        "max_quantity": max_quantity,
        "estimated_trade_risk": float(estimated_trade_risk),
        "risk_budget": float(capital * risk_fraction),
        "daily_loss_limit": float(daily_loss_limit),
        "projected_daily_pnl": float(projected_daily_pnl),
        "open_positions_count": open_positions_count,
    }
