"""Basic position sizing. Does not guarantee maximum loss in gap markets."""
from config.settings import settings


def calculate_quantity(
    capital: float,
    entry_price: float,
    stop_price: float,
    risk_fraction: float | None = None,
) -> int:
    if capital <= 0 or entry_price <= 0 or stop_price <= 0:
        raise ValueError("Capital and prices must be positive.")
    if stop_price >= entry_price:
        raise ValueError("For a long trade, stop_price must be below entry_price.")
    risk_fraction = settings.risk_per_trade if risk_fraction is None else risk_fraction
    if not 0 < risk_fraction <= 0.02:
        raise ValueError("risk_fraction must be greater than 0 and at most 2%.")
    risk_budget = capital * risk_fraction
    risk_per_share = entry_price - stop_price
    quantity_by_risk = int(risk_budget // risk_per_share)
    quantity_by_cash = int(capital // entry_price)
    return max(0, min(quantity_by_risk, quantity_by_cash))
