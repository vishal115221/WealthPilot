import pytest

from data.market_sessions import (
    generate_expected_sessions,
    market_local_now,
)
from data.market_calendar import (
    MarketCalendarService,
    MarketCalendarUnavailable,
    UnsupportedMarketCalendar,
    is_trading_day,
)


def test_nse_regular_5m_candle_count():
    result = generate_expected_sessions(
        "NSE", "2026-11-12", "2026-11-12", "5m"
    )
    regular = result[
        (result.session_type == "REGULAR")
        & (result.data_type == "CANDLE")
    ]
    assert len(regular) == 75
    assert regular.iloc[0].timestamp.strftime("%H:%M") == "09:15"
    assert regular.iloc[-1].timestamp.strftime("%H:%M") == "15:25"


def test_nse_auctions_are_events_not_candles():
    result = generate_expected_sessions(
        "NSE", "2026-11-12", "2026-11-12", "5m"
    )
    auctions = result[result.data_type == "AUCTION_EVENT"]
    assert set(auctions.session_type) == {
        "PRE_OPEN_AUCTION", "CLOSING_AUCTION"
    }
    assert len(auctions) == 2


def test_us_extended_and_regular_5m_counts():
    result = generate_expected_sessions(
        "US", "2026-11-12", "2026-11-12", "5m"
    )
    counts = result[result.data_type == "CANDLE"].groupby(
        "session_type"
    ).size().to_dict()
    assert counts == {
        "PRE_MARKET": 66,
        "REGULAR": 78,
        "POST_MARKET": 48,
    }


def test_us_regular_only_excludes_extended_sessions():
    result = generate_expected_sessions(
        "US", "2026-11-12", "2026-11-12", "5m",
        include_extended=False,
    )
    assert set(result.session_type) == {"REGULAR"}


def test_us_daylight_saving_is_timezone_aware():
    before = generate_expected_sessions(
        "US", "2026-10-30", "2026-10-30", "1d"
    )
    after = generate_expected_sessions(
        "US", "2026-11-02", "2026-11-02", "1d"
    )
    before_open = before.iloc[0].timestamp
    after_open = after.iloc[0].timestamp
    assert before_open.strftime("%H:%M") == "09:30"
    assert after_open.strftime("%H:%M") == "09:30"
    assert before_open.tz_convert("UTC").hour == 13
    assert after_open.tz_convert("UTC").hour == 14


def test_weekends_and_supplied_holidays_are_excluded():
    result = generate_expected_sessions(
        "NSE", "2026-11-13", "2026-11-16", "1d",
        holidays=["2026-11-16"],
    )
    assert set(result.timestamp.dt.date.astype(str)) == {"2026-11-13"}


def test_daily_interval_only_generates_regular_candles():
    result = generate_expected_sessions(
        "US", "2026-11-12", "2026-11-12", "1d"
    )
    candles = result[result.data_type == "CANDLE"]
    assert len(candles) == 1
    assert candles.iloc[0].session_type == "REGULAR"


def test_invalid_market_interval_and_date_are_rejected():
    with pytest.raises(ValueError):
        generate_expected_sessions(
            "UNKNOWN", "2026-11-12", "2026-11-12"
        )
    with pytest.raises(ValueError):
        generate_expected_sessions(
            "NSE", "2026-11-12", "2026-11-12", "2m"
        )
    with pytest.raises(ValueError):
        generate_expected_sessions(
            "NSE", "2026-11-13", "2026-11-12"
        )


def test_market_local_now_converts_aware_timestamp():
    result = market_local_now("US", "2026-11-12T14:30:00+00:00")
    assert result.strftime("%H:%M") == "09:30"
    assert str(result.tz) == "America/New_York"


def test_naive_now_is_rejected():
    with pytest.raises(ValueError):
        market_local_now("NSE", "2026-11-12 09:15")



def test_nse_official_2026_trading_holiday_is_excluded():
    assert not is_trading_day("NSE", "2026-11-10")
    result = generate_expected_sessions(
        "NSE", "2026-11-09", "2026-11-11", "1d"
    )
    assert set(result.timestamp.dt.date.astype(str)) == {
        "2026-11-09", "2026-11-11"
    }


def test_us_thanksgiving_is_excluded():
    assert not is_trading_day("US", "2026-11-26")


def test_exchange_aliases_share_validated_calendar():
    assert is_trading_day("NFO", "2026-11-13") == is_trading_day(
        "NSE", "2026-11-13"
    )
    assert is_trading_day("NASDAQ", "2026-11-13") == is_trading_day(
        "NYSE", "2026-11-13"
    )


def test_calendar_manual_overrides_and_conflicts():
    service = MarketCalendarService()
    assert not service.is_trading_day(
        "NSE", "2026-11-13", holiday_overrides=["2026-11-13"]
    )
    assert service.is_trading_day(
        "NSE", "2026-11-14", special_sessions=["2026-11-14"]
    )
    with pytest.raises(ValueError, match="both"):
        service.is_trading_day(
            "NSE", "2026-11-13",
            holiday_overrides=["2026-11-13"],
            special_sessions=["2026-11-13"],
        )


def test_unsupported_exchange_fails_closed():
    with pytest.raises(UnsupportedMarketCalendar):
        is_trading_day("MCX", "2026-11-13")


def test_calendar_provider_failure_fails_closed():
    def broken_calendar_factory(_name):
        raise RuntimeError("calendar package unavailable")

    service = MarketCalendarService(calendar_factory=broken_calendar_factory)
    with pytest.raises(MarketCalendarUnavailable):
        service.is_trading_day("NSE", "2026-11-13")
