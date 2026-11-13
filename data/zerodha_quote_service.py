
"""Read-only market quote service for paper portfolio valuation."""

from datetime import datetime
from math import isfinite
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")
MAX_QUOTE_AGE_SECONDS = 120
MAX_INSTRUMENTS_PER_REQUEST = 500


def _parse_timestamp(value):
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str) and value.strip():
        timestamp = datetime.fromisoformat(value.strip())
    else:
        raise ValueError("Quote timestamp is missing or invalid.")

    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=IST)

    return timestamp.astimezone(IST)


def fetch_paper_position_quotes(
    client,
    positions,
    *,
    now=None,
    max_age_seconds=MAX_QUOTE_AGE_SECONDS,
):
    """Fetch and validate batched NSE quotes for open paper positions."""

    if not positions:
        return {}

    instruments = []
    for position in positions:
        exchange = str(position["exchange"]).strip().upper()
        symbol = str(position["symbol"]).strip().upper()

        if exchange != "NSE" or not symbol:
            raise ValueError("Only valid NSE positions are supported.")

        instrument = f"{exchange}:{symbol}"
        if instrument not in instruments:
            instruments.append(instrument)

    if len(instruments) > MAX_INSTRUMENTS_PER_REQUEST:
        raise ValueError("Too many instruments for one quote request.")

    if max_age_seconds <= 0:
        raise ValueError("max_age_seconds must be positive.")

    current_time = (
        datetime.now(IST)
        if now is None
        else _parse_timestamp(now)
    )

    # Read-only Kite Connect market quote call.
    response = client.quote(instruments)

    if not isinstance(response, dict):
        raise RuntimeError("Invalid quote response from Zerodha.")

    result = {}

    for instrument in instruments:
        quote = response.get(instrument)

        if not isinstance(quote, dict):
            raise RuntimeError(f"Quote missing for {instrument}.")

        try:
            price = float(quote["last_price"])
        except (KeyError, TypeError, ValueError):
            raise RuntimeError(f"Invalid price for {instrument}.")

        if not isfinite(price) or price <= 0:
            raise RuntimeError(f"Invalid price for {instrument}.")

        quote_time = _parse_timestamp(quote.get("timestamp"))
        age_seconds = (current_time - quote_time).total_seconds()

        if age_seconds < -5:
            raise RuntimeError(f"Future quote timestamp for {instrument}.")

        if age_seconds > max_age_seconds:
            raise RuntimeError(f"Stale quote for {instrument}.")

        last_trade_time = quote.get("last_trade_time")

        result[instrument] = {
            "symbol": instrument.split(":", 1)[1],
            "exchange": "NSE",
            "last_price": price,
            "quote_timestamp": quote_time.isoformat(),
            "last_trade_time": (
                _parse_timestamp(last_trade_time).isoformat()
                if last_trade_time else None
            ),
            "age_seconds": age_seconds,
        }

    return result
