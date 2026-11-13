"""Session-aware timestamp generation for NSE and US equities.

Continuous sessions generate candles. Auction sessions generate event markers,
not synthetic OHLC candles. Holiday lists must be supplied by the caller.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Iterable
from zoneinfo import ZoneInfo

import pandas as pd

from data.market_calendar import is_trading_day


@dataclass(frozen=True)
class SessionWindow:
    market: str
    session_type: str
    timezone: str
    start: time
    end: time
    continuous: bool


NSE_SESSIONS = (
    SessionWindow("NSE", "REGULAR", "Asia/Kolkata",
                  time(9, 15), time(15, 30), True),
    SessionWindow("NSE", "PRE_OPEN_AUCTION", "Asia/Kolkata",
                  time(9, 0), time(9, 15), False),
    SessionWindow("NSE", "CLOSING_AUCTION", "Asia/Kolkata",
                  time(15, 40), time(16, 0), False),
)

US_SESSIONS = (
    SessionWindow("US", "PRE_MARKET", "America/New_York",
                  time(4, 0), time(9, 30), True),
    SessionWindow("US", "REGULAR", "America/New_York",
                  time(9, 30), time(16, 0), True),
    SessionWindow("US", "POST_MARKET", "America/New_York",
                  time(16, 0), time(20, 0), True),
)


def _market_sessions(market: str):
    key = market.strip().upper()
    if key == "NSE":
        return NSE_SESSIONS
    if key in {"US", "NASDAQ", "NYSE"}:
        return US_SESSIONS
    raise ValueError("Supported markets: NSE, US, NASDAQ, NYSE.")


def generate_expected_sessions(
    market: str,
    start_date: date | str,
    end_date: date | str,
    interval: str = "5m",
    *,
    include_extended: bool = True,
    include_auctions: bool = True,
    holidays: Iterable[date | str] = (),
) -> pd.DataFrame:
    """Generate expected candle starts and separate auction event markers.

    Supported intervals: 5m, 15m, 1h, 1d.
    US extended sessions are included when include_extended=True.
    NSE auction sessions are event markers, never OHLC candle timestamps.
    """
    sessions = _market_sessions(market)
    market_key = "NSE" if market.strip().upper() == "NSE" else "US"

    start = pd.Timestamp(start_date).date()
    end = pd.Timestamp(end_date).date()
    if end < start:
        raise ValueError("end_date must be on or after start_date.")

    minutes = {"5m": 5, "15m": 15, "1h": 60}
    if interval != "1d" and interval not in minutes:
        raise ValueError("Supported intervals: 5m, 15m, 1h, 1d.")

    holiday_dates = {pd.Timestamp(day).date() for day in holidays}
    rows = []
    current = start

    while current <= end:
        if (
            current not in holiday_dates
            and is_trading_day(market_key, current)
        ):
            for session in sessions:
                is_auction = not session.continuous
                if is_auction and not include_auctions:
                    continue
                if session.session_type != "REGULAR" and not (
                    include_extended or is_auction
                ):
                    continue

                zone = ZoneInfo(session.timezone)
                session_start = datetime.combine(
                    current, session.start, tzinfo=zone
                )
                session_end = datetime.combine(
                    current, session.end, tzinfo=zone
                )

                if is_auction:
                    # One event marker; auction phases are not OHLC candles.
                    rows.append({
                        "timestamp": session_start,
                        "market": market_key,
                        "session_type": session.session_type,
                        "data_type": "AUCTION_EVENT",
                        "timezone": session.timezone,
                    })
                    continue

                if interval == "1d":
                    if session.session_type == "REGULAR":
                        rows.append({
                            "timestamp": session_start,
                            "market": market_key,
                            "session_type": session.session_type,
                            "data_type": "CANDLE",
                            "timezone": session.timezone,
                        })
                    continue

                step = timedelta(minutes=minutes[interval])
                cursor = session_start
                while cursor + step <= session_end:
                    rows.append({
                        "timestamp": cursor,
                        "market": market_key,
                        "session_type": session.session_type,
                        "data_type": "CANDLE",
                        "timezone": session.timezone,
                    })
                    cursor += step

        current += timedelta(days=1)

    result = pd.DataFrame(
        rows,
        columns=["timestamp", "market", "session_type",
                 "data_type", "timezone"],
    )
    if not result.empty:
        result = result.sort_values("timestamp").reset_index(drop=True)
    return result


def market_local_now(market: str, now=None) -> pd.Timestamp:
    """Convert a timezone-aware instant to the market's local time."""
    sessions = _market_sessions(market)
    timestamp = (
        pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    )
    if timestamp.tzinfo is None:
        raise ValueError("now must include a timezone offset.")
    return timestamp.tz_convert(sessions[0].timezone)
