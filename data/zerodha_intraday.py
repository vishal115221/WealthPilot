"""Read-only Zerodha intraday candle retrieval and validation."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from data.providers.base import validate_candles
from config.capabilities import require_capabilities


IST = ZoneInfo("Asia/Kolkata")
SUPPORTED_INTERVALS = {
    "1 minute": ("minute", 30),
    "5 minutes": ("5minute", 90),
    "15 minutes": ("15minute", 180),
}


def fetch_intraday_candles(
    kite_client,
    instrument_token,
    *,
    interval="5 minutes",
    lookback_days=5,
    now=None,
    capability_db_path=None,
):
    """Fetch validated intraday candles for one instrument using Kite Connect.

    Lookback limits are deliberately conservative. This function is read-only
    and does not create or modify broker orders.
    """
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capabilities(("market.india", "exchange.nse", "segment.nse_cash"), **capability_kwargs)
    if interval not in SUPPORTED_INTERVALS:
        raise ValueError(
            f"Unsupported interval. Choose one of: {', '.join(SUPPORTED_INTERVALS)}."
        )
    api_interval, max_days = SUPPORTED_INTERVALS[interval]
    if isinstance(lookback_days, bool) or not isinstance(lookback_days, int):
        raise ValueError("lookback_days must be a positive integer.")
    if lookback_days <= 0 or lookback_days > max_days:
        raise ValueError(
            f"{interval} candles support a lookback from 1 to {max_days} days here."
        )
    try:
        token = int(instrument_token)
    except (TypeError, ValueError) as exc:
        raise ValueError("A valid numeric Zerodha instrument token is required.") from exc
    if token <= 0:
        raise ValueError("A valid positive Zerodha instrument token is required.")
    if not hasattr(kite_client, "historical_data"):
        raise TypeError("kite_client must provide historical_data().")

    end_time = datetime.now(IST) if now is None else now
    if not isinstance(end_time, datetime):
        raise TypeError("now must be a datetime value.")
    if end_time.tzinfo is None:
        end_time = end_time.replace(tzinfo=IST)
    else:
        end_time = end_time.astimezone(IST)
    start_time = end_time - timedelta(days=lookback_days)

    candles = kite_client.historical_data(
        instrument_token=token,
        from_date=start_time,
        to_date=end_time,
        interval=api_interval,
        continuous=False,
        oi=False,
    )
    if not isinstance(candles, list) or not candles:
        raise ValueError("Zerodha returned no intraday candles for this instrument.")

    frame = pd.DataFrame(candles)
    required = {"date", "open", "high", "low", "close", "volume"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(
            f"Zerodha candle response is missing fields: {sorted(missing)}."
        )

    frame = frame.rename(columns={
        "date": "Date",
        "open": "Open",
        "high": "High",
        "low": "Low",
        "close": "Close",
        "volume": "Volume",
    })
    frame = frame.set_index("Date")
    return validate_candles(frame)
