from __future__ import annotations

from datetime import time
from typing import Iterable

import pandas as pd

from data.market_sessions import generate_expected_sessions
from data.quality import CandleQualityReport, assess_candle_quality


TIMEZONES = {
    "NSE": "Asia/Kolkata",
    "US": "America/New_York",
    "NASDAQ": "America/New_York",
    "NYSE": "America/New_York",
}

REGULAR_CLOSES = {
    "NSE": time(15, 30),
    "US": time(16, 0),
    "NASDAQ": time(16, 0),
    "NYSE": time(16, 0),
}

DURATIONS = {
    "5m": pd.Timedelta(minutes=5),
    "15m": pd.Timedelta(minutes=15),
    "1h": pd.Timedelta(hours=1),
}


def assess_session_aware_quality(
    frame: pd.DataFrame,
    *,
    market: str,
    start_date,
    end_date,
    interval: str,
    now,
    holidays: Iterable = (),
    include_extended: bool = False,
    max_staleness=None,
    source: str | None = None,
) -> CandleQualityReport:

    key = market.strip().upper()
    if key not in TIMEZONES:
        raise ValueError("Supported markets: NSE, US, NASDAQ, NYSE.")

    timezone = TIMEZONES[key]

    current = pd.Timestamp(now)
    if current.tzinfo is None:
        raise ValueError("now must include a timezone offset.")
    current = current.tz_convert(timezone)

    expected = generate_expected_sessions(
        key,
        start_date,
        end_date,
        interval,
        include_extended=include_extended,
        include_auctions=False,
        holidays=holidays,
    )

    expected = expected.loc[
        expected["data_type"] == "CANDLE"
    ].copy()

    if interval == "1d":
        completed_dates = set()

        for row in expected.itertuples(index=False):
            if row.session_type != "REGULAR":
                continue

            day = pd.Timestamp(row.timestamp).date()
            close = pd.Timestamp.combine(
                day, REGULAR_CLOSES[key]
            ).tz_localize(timezone)

            if close <= current:
                completed_dates.add(day)

        expected_rows = expected.loc[
            expected["timestamp"].map(
                lambda value: pd.Timestamp(value).date()
                in completed_dates
            )
        ]

        expected_index = pd.DatetimeIndex(
            expected_rows["timestamp"]
        )

    else:
        if interval not in DURATIONS:
            raise ValueError(
                "Supported intervals: 5m, 15m, 1h, 1d."
            )


        expected_index_all = pd.DatetimeIndex(
            expected["timestamp"]
        )

        if expected_index_all.empty:
            expected_index = expected_index_all.tz_localize("UTC")
        else:
            expected_index = expected_index_all.tz_convert("UTC")

        expected_index = expected_index[
            (
                expected_index + DURATIONS[interval]
                <= current.tz_convert("UTC")
            )
        ]

    if not isinstance(frame, pd.DataFrame):
        raise TypeError("frame must be a pandas DataFrame.")

    if not frame.empty and not isinstance(
        frame.index, pd.DatetimeIndex
    ):
        raise TypeError("Candles must use a DatetimeIndex.")

    completed_frame = frame.copy()

    if not completed_frame.empty:
        actual = pd.DatetimeIndex(
            pd.to_datetime(completed_frame.index, errors="coerce")
        )

        if actual.isna().any():
            raise ValueError("Invalid candle timestamps.")

        if actual.tz is None:
            actual = actual.tz_localize(
                timezone, ambiguous="raise", nonexistent="raise"
            )
        else:
            actual = actual.tz_convert("UTC")

        if interval == "1d":
            local_actual = actual.tz_convert(timezone)
            keep = [
                stamp.date() in completed_dates
                for stamp in local_actual
            ]
        else:
            if interval not in DURATIONS:
                raise ValueError(
                    "Supported intervals: 5m, 15m, 1h, 1d."
                )
            keep = (
                actual + DURATIONS[interval]
                <= current.tz_convert("UTC")
            )

        completed_frame = completed_frame.loc[keep].copy()
        completed_frame.index = actual[keep]



    if interval == "1d":
        candle_duration = pd.Timedelta(
            hours=6,
            minutes=15 if key == "NSE" else 30
        )
    else:
        candle_duration = DURATIONS[interval]

    return assess_candle_quality(
        completed_frame,
        interval=interval,
        now=current,
        expected_index=expected_index,
        max_staleness=max_staleness,
        candle_duration=candle_duration,
        source=source,
        exchange_timezone="UTC",
    )
