import pandas as pd
import pytest

from data.market_data_quality import assess_session_aware_quality


def make_candles(index):
    return pd.DataFrame({
        "Open": [100] * len(index),
        "High": [102] * len(index),
        "Low": [99] * len(index),
        "Close": [101] * len(index),
        "Volume": [1000] * len(index),
    }, index=index)


def test_nse_excludes_future_incomplete_candle():
    index = pd.DatetimeIndex([
        "2026-11-12 09:15",
        "2026-11-12 09:20",
        "2026-11-12 09:25",
        "2026-11-12 09:30",
    ])

    report = assess_session_aware_quality(
        make_candles(index),
        market="NSE",
        start_date="2026-11-12",
        end_date="2026-11-12",
        interval="5m",
        now="2026-11-12 09:31:00+05:30",
    )

    assert report.valid
    assert report.missing_count == 0
    assert report.candle_count == 3


def test_nse_missing_completed_candle_detected():
    index = pd.DatetimeIndex([
        "2026-11-12 09:15",
        "2026-11-12 09:25",
    ])

    report = assess_session_aware_quality(
        make_candles(index),
        market="NSE",
        start_date="2026-11-12",
        end_date="2026-11-12",
        interval="5m",
        now="2026-11-12 09:31:00+05:30",
    )

    assert report.missing_count == 1
    assert not report.valid


def test_holiday_has_no_expected_candles():
    report = assess_session_aware_quality(
        make_candles(pd.DatetimeIndex([])),
        market="NSE",
        start_date="2026-11-12",
        end_date="2026-11-12",
        interval="5m",
        now="2026-11-12 10:00:00+05:30",
        holidays=["2026-11-12"],
    )

    assert report.missing_count == 0
    assert report.candle_count == 0


def test_us_intraday_uses_new_york_timezone():
    index = pd.DatetimeIndex([
        "2026-11-12 09:30",
        "2026-11-12 09:35",
    ])

    report = assess_session_aware_quality(
        make_candles(index),
        market="US",
        start_date="2026-11-12",
        end_date="2026-11-12",
        interval="5m",
        now="2026-11-12 09:41:00-05:00",
    )

    assert report.valid
    assert report.candle_count == 2


def test_daily_candle_not_expected_before_close():
    index = pd.DatetimeIndex(["2026-11-12 09:30"])

    report = assess_session_aware_quality(
        make_candles(index),
        market="US",
        start_date="2026-11-12",
        end_date="2026-11-12",
        interval="1d",
        now="2026-11-12 15:00:00-05:00",
    )

    assert report.candle_count == 0
    assert report.missing_count == 0


def test_daily_candle_expected_after_close():
    index = pd.DatetimeIndex(["2026-11-12 09:30"])

    report = assess_session_aware_quality(
        make_candles(index),
        market="US",
        start_date="2026-11-12",
        end_date="2026-11-12",
        interval="1d",
        now="2026-11-12 16:05:00-05:00",
    )

    assert report.candle_count == 1
    assert report.missing_count == 0
    assert report.valid


def test_naive_now_is_rejected():
    with pytest.raises(ValueError):
        assess_session_aware_quality(
            make_candles(
                pd.DatetimeIndex(["2026-11-12 09:15"])
            ),
            market="NSE",
            start_date="2026-11-12",
            end_date="2026-11-12",
            interval="5m",
            now="2026-11-12 10:00:00",
        )
