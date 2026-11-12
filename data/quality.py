from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional

import pandas as pd


@dataclass(frozen=True)
class CandleQualityReport:
    source: Optional[str]
    interval: str
    candle_count: int
    duplicate_count: int
    unsorted: bool
    missing_count: Optional[int]
    latest_timestamp_utc: Optional[str]
    age_seconds: Optional[float]
    stale: Optional[bool]
    exchange_timezone: str
    valid: bool
    issues: tuple[str, ...]

    def to_dict(self) -> dict:
        result = asdict(self)
        result["issues"] = list(self.issues)
        return result


def _as_utc_index(index, exchange_timezone):
    timestamps = pd.DatetimeIndex(pd.to_datetime(index, errors="coerce"))

    if timestamps.isna().any():
        raise ValueError("Candle index contains invalid timestamps.")

    if timestamps.tz is None:
        timestamps = timestamps.tz_localize(
            exchange_timezone, ambiguous="raise", nonexistent="raise"
        )

    return timestamps.tz_convert("UTC")


def assess_candle_quality(
    frame: pd.DataFrame,
    *,
    interval: str,
    now=None,
    expected_index=None,
    max_staleness=None,
    candle_duration=None,
    source: Optional[str] = None,
    exchange_timezone: str = "UTC",
) -> CandleQualityReport:

    if not interval or not interval.strip():
        raise ValueError("interval is required.")

    if not isinstance(frame, pd.DataFrame):
        raise TypeError("frame must be a pandas DataFrame.")

    expected = None
    if expected_index is not None:
        expected = _as_utc_index(expected_index, exchange_timezone)

    if frame.empty:
        missing = len(expected) if expected is not None else None
        issues = ["No candles supplied."]

        if missing:
            issues.append(f"{missing} expected candle(s) are missing.")

        return CandleQualityReport(
            source=source,
            interval=interval,
            candle_count=0,
            duplicate_count=0,
            unsorted=False,
            missing_count=missing,
            latest_timestamp_utc=None,
            age_seconds=None,
            stale=None,
            exchange_timezone=exchange_timezone,
            valid=False,
            issues=tuple(issues),
        )

    if not isinstance(frame.index, pd.DatetimeIndex):
        raise TypeError("Candles must use a DatetimeIndex.")

    utc_index = _as_utc_index(frame.index, exchange_timezone)

    duplicates = int(utc_index.duplicated(keep="first").sum())
    unsorted = not utc_index.is_monotonic_increasing

    issues = []

    if duplicates:
        issues.append(f"{duplicates} duplicate timestamp(s).")

    if unsorted:
        issues.append("Candle timestamps are not sorted.")

    missing = None

    if expected is not None:
        missing = int(len(expected.difference(utc_index)))

        if missing:
            issues.append(f"{missing} expected candle(s) are missing.")

    latest = utc_index.max()
    age_seconds = None
    stale = None

    if now is not None:
        current = pd.Timestamp(now)

        if current.tzinfo is None:
            raise ValueError("now must include a timezone.")

        current = current.tz_convert("UTC")

        duration = (
            pd.Timedelta(candle_duration)
            if candle_duration is not None
            else pd.Timedelta(0)
        )

        if duration < pd.Timedelta(0):
            raise ValueError("candle_duration cannot be negative.")

        candle_close = latest + duration
        age_seconds = (current - candle_close).total_seconds()

        if age_seconds < 0:
            issues.append("Latest completed candle is in the future.")

    if max_staleness is not None:
        if now is None:
            raise ValueError("now is required when max_staleness is set.")

        threshold = pd.Timedelta(max_staleness).total_seconds()

        if threshold < 0:
            raise ValueError("max_staleness cannot be negative.")

        stale = age_seconds > threshold

        if stale:
            issues.append("Latest candle is older than the allowed threshold.")

    valid = (
        duplicates == 0
        and not unsorted
        and missing in (None, 0)
        and stale is not True
        and not any("future" in issue for issue in issues)
    )

    return CandleQualityReport(
        source=source,
        interval=interval,
        candle_count=len(frame),
        duplicate_count=duplicates,
        unsorted=unsorted,
        missing_count=missing,
        latest_timestamp_utc=latest.isoformat(),
        age_seconds=age_seconds,
        stale=stale,
        exchange_timezone=exchange_timezone,
        valid=valid,
        issues=tuple(issues),
    )
