import pytest

from data.market_sessions import (
    generate_expected_sessions,
    market_local_now,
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
