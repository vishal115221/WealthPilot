"""Exchange-aware trading-day calendar service.

Calendar schedules are supplied by the version-pinned pandas-market-calendars
package. The package is an offline rules database, not a live exchange feed.
Official exchange notices and approved one-off overrides must take precedence.
Unknown exchanges and calendar failures fail closed.
"""
from __future__ import annotations

from datetime import date
from typing import Callable, Iterable

import pandas_market_calendars as mcal


class MarketCalendarError(RuntimeError):
    """Base error for market calendar failures."""


class UnsupportedMarketCalendar(MarketCalendarError):
    """Raised when no validated calendar is configured for an exchange."""


class MarketCalendarUnavailable(MarketCalendarError):
    """Raised when a configured calendar cannot provide a schedule."""


# Derivative segments traded on the same exchange inherit that exchange's
# trading-day calendar. MCX is deliberately not mapped until its product-
# specific day/session rules have been validated.
EXCHANGE_CALENDAR_MAP = {
    "NSE": "NSE",
    "NFO": "NSE",
    "CDS": "NSE",
    "BSE": "BSE",
    "BFO": "BSE",
    "US": "NYSE",
    "NYSE": "NYSE",
    "NASDAQ": "NYSE",
}


def _as_date(value: date | str) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError("Trading date must be a date or ISO YYYY-MM-DD.") from exc


class MarketCalendarService:
    """Resolve exchange sessions with explicit one-off overrides.

    holiday_overrides force a date closed. special_sessions force a date open
    (for example, a formally announced special trading session). A date cannot
    appear in both sets. Special-session hours must still come from the
    exchange notice; this service only answers the trading-day question.
    """

    def __init__(self, calendar_factory: Callable = mcal.get_calendar):
        self._calendar_factory = calendar_factory
        self._calendars = {}

    def _calendar(self, exchange: str):
        key = str(exchange).strip().upper()
        calendar_name = EXCHANGE_CALENDAR_MAP.get(key)
        if calendar_name is None:
            raise UnsupportedMarketCalendar(
                f"No validated trading calendar is configured for {key or exchange!r}."
            )

        if calendar_name not in self._calendars:
            try:
                self._calendars[calendar_name] = self._calendar_factory(
                    calendar_name
                )
            except Exception as exc:
                raise MarketCalendarUnavailable(
                    f"Could not load the {calendar_name} trading calendar."
                ) from exc

        return self._calendars[calendar_name]

    def is_trading_day(
        self,
        exchange: str,
        trading_date: date | str,
        *,
        holiday_overrides: Iterable[date | str] = (),
        special_sessions: Iterable[date | str] = (),
    ) -> bool:
        day = _as_date(trading_date)
        holidays = {_as_date(item) for item in holiday_overrides}
        special = {_as_date(item) for item in special_sessions}

        if holidays & special:
            raise ValueError(
                "A date cannot be both a holiday override and a special session."
            )
        if day in holidays:
            return False
        if day in special:
            return True

        calendar = self._calendar(exchange)
        try:
            schedule = calendar.schedule(
                start_date=day.isoformat(),
                end_date=day.isoformat(),
            )
        except Exception as exc:
            raise MarketCalendarUnavailable(
                f"Could not determine whether {exchange} is open on {day}."
            ) from exc

        return not schedule.empty


    def session_close_at(self, exchange: str, trading_date: date | str):
        """Return the official scheduled close as a timezone-aware datetime.

        Returns None when the exchange has no regular session on the date.
        Special-session hours require an explicit exchange-notice override and
        are intentionally not guessed by this offline calendar service.
        """
        day = _as_date(trading_date)
        calendar = self._calendar(exchange)
        try:
            schedule = calendar.schedule(
                start_date=day.isoformat(),
                end_date=day.isoformat(),
            )
        except Exception as exc:
            raise MarketCalendarUnavailable(
                f"Could not resolve the {exchange} session close for {day}."
            ) from exc
        if schedule.empty:
            return None
        close_value = schedule.iloc[0]["market_close"]
        return close_value.to_pydatetime() if hasattr(close_value, "to_pydatetime") else close_value



default_market_calendar = MarketCalendarService()


def is_trading_day(
    exchange: str,
    trading_date: date | str,
    *,
    holiday_overrides: Iterable[date | str] = (),
    special_sessions: Iterable[date | str] = (),
) -> bool:
    """Check a trading date using the shared default calendar service."""
    return default_market_calendar.is_trading_day(
        exchange,
        trading_date,
        holiday_overrides=holiday_overrides,
        special_sessions=special_sessions,
    )
