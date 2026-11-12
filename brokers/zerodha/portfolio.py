
"""Read-only Zerodha portfolio data service."""

from brokers.zerodha.client import get_authenticated_client


def get_portfolio_snapshot(client=None):
    """
    Fetch a read-only snapshot of the Zerodha account.

    Supports an injected client for automated testing.
    Does not place, modify or cancel orders.
    """
    kite = client if client is not None else get_authenticated_client()

    profile = kite.profile()
    holdings = kite.holdings()
    positions = kite.positions()
    margins = kite.margins()
    orders = kite.orders()
    trades = kite.trades()

    return {
        "profile": profile,
        "holdings": holdings,
        "positions": {
            "net": positions.get("net", []),
            "day": positions.get("day", []),
        },
        "margins": margins,
        "orders": orders,
        "trades": trades,
    }
