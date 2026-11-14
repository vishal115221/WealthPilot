"""Read-only ATR sourcing for Paper trailing-stop previews and updates."""

from datetime import datetime
from math import isfinite
from zoneinfo import ZoneInfo

import pandas as pd

from data.providers.base import validate_candles
from data.zerodha_intraday import fetch_intraday_candles
from instruments.models import AssetClass, InstrumentType, Market
from instruments.store import InstrumentStore
from scanner.indicators import add_indicators


IST = ZoneInfo("Asia/Kolkata")
MIN_ATR_CANDLES = 20


def _as_ist(value):
    timestamp = pd.Timestamp(value)
    if timestamp.tzinfo is None:
        return timestamp.tz_localize(IST)
    return timestamp.tz_convert(IST)


def _instrument_tokens(positions, instrument_store):
    instruments = instrument_store.list_instruments(
        market=Market.INDIA,
        exchange="NSE",
        asset_class=AssetClass.EQUITY,
        instrument_type=InstrumentType.SPOT,
        active_only=True,
    )
    by_symbol = {}
    for instrument in instruments:
        if instrument.provider_token:
            by_symbol.setdefault(instrument.symbol.upper(), []).append(
                instrument.provider_token
            )

    tokens = {}
    missing = []
    for position in positions:
        symbol = str(position["symbol"]).strip().upper()
        matches = by_symbol.get(symbol, [])
        if len(matches) != 1:
            missing.append({
                "instrument": f'NSE:{symbol}',
                "reason": "INSTRUMENT_TOKEN_MISSING_OR_AMBIGUOUS",
            })
            continue
        try:
            token = int(matches[0])
            if token <= 0:
                raise ValueError
        except (TypeError, ValueError):
            missing.append({
                "instrument": f"NSE:{symbol}",
                "reason": "INVALID_INSTRUMENT_TOKEN",
            })
            continue
        tokens[symbol] = token
    return tokens, missing


def _daily_candles(kite_client, token, now):
    end = now.to_pydatetime()
    start = (now - pd.Timedelta(days=180)).to_pydatetime()
    rows = kite_client.historical_data(
        instrument_token=token,
        from_date=start,
        to_date=end,
        interval="day",
        continuous=False,
        oi=False,
    )
    if not isinstance(rows, list) or not rows:
        raise ValueError("Zerodha returned no daily candles.")
    frame = pd.DataFrame(rows)
    required = {"date", "open", "high", "low", "close", "volume"}
    if not required.issubset(frame.columns):
        raise ValueError("Zerodha daily candle response is incomplete.")
    frame = frame.rename(columns={
        "date": "Date", "open": "Open", "high": "High",
        "low": "Low", "close": "Close", "volume": "Volume",
    }).set_index("Date")
    frame = validate_candles(frame)
    # The current session's daily candle is still forming; never use it.
    index = pd.to_datetime(frame.index)
    local_dates = [
        _as_ist(item).date() for item in index
    ]
    frame = frame.loc[[day < now.date() for day in local_dates]]
    return frame


def build_paper_position_atrs(
    kite_client,
    positions,
    *,
    instrument_store=None,
    now=None,
):
    """Return ATR values keyed by NSE:symbol, using completed candles only.

    INTRADAY positions use 5-minute candles; SWING and UNATTRIBUTED positions
    use daily candles. Missing/ambiguous instrument mappings or inadequate
    candle history are reported as skipped rather than guessed.
    """
    if kite_client is None or not hasattr(kite_client, "historical_data"):
        raise TypeError("A read-only Zerodha historical-data client is required.")
    if not isinstance(positions, (list, tuple)):
        raise TypeError("positions must be a list or tuple.")
    current = _as_ist(datetime.now(IST) if now is None else now)
    store = instrument_store if instrument_store is not None else InstrumentStore()
    tokens, skipped = _instrument_tokens(positions, store)
    atrs = {}

    for position in positions:
        symbol = str(position["symbol"]).strip().upper()
        key = f'NSE:{symbol}'
        if symbol not in tokens:
            continue
        strategy = str(position.get("strategy") or "UNATTRIBUTED").upper()
        try:
            if strategy == "INTRADAY":
                frame = fetch_intraday_candles(
                    kite_client, tokens[symbol], interval="5 minutes",
                    lookback_days=5, now=current.to_pydatetime(),
                )
                # Kite timestamps mark candle starts. Discard a still-forming bar.
                completed_before = current - pd.Timedelta(minutes=5)
                frame = frame.loc[
                    [_as_ist(item) <= completed_before for item in frame.index]
                ]
            else:
                frame = _daily_candles(kite_client, tokens[symbol], current)

            if len(frame) < MIN_ATR_CANDLES:
                raise ValueError("INSUFFICIENT_COMPLETED_CANDLES")
            atr_frame = add_indicators(frame)
            value = float(atr_frame["ATR_14"].iloc[-1])
            if not isfinite(value) or value <= 0:
                raise ValueError("ATR_NOT_AVAILABLE")
            atrs[key] = value
        except Exception as exc:
            skipped.append({
                "instrument": key,
                "reason": str(exc)[:180],
            })

    return {"atr_by_instrument": atrs, "skipped": skipped}
