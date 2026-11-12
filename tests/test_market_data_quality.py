import pandas as pd
import pytest
from data.quality import assess_candle_quality


def candles(index):
    return pd.DataFrame({
        "Open": [100] * len(index),
        "High": [102] * len(index),
        "Low": [99] * len(index),
        "Close": [101] * len(index),
        "Volume": [1000] * len(index),
    }, index=index)


def test_clean_ist_candles():
    index = pd.date_range(
        "2026-11-12 09:15", periods=3, freq="5min",
        tz="Asia/Kolkata"
    )
    report = assess_candle_quality(
        candles(index), interval="5m",
        now="2026-11-12 04:00:00+00:00",
        max_staleness="1h",
        source="test",
        exchange_timezone="Asia/Kolkata",
    )
    assert report.valid
    assert report.duplicate_count == 0
    assert report.stale is False


def test_duplicate_timestamps_are_detected():
    index = pd.DatetimeIndex([
        "2026-11-12 09:15", "2026-11-12 09:15"
    ])
    report = assess_candle_quality(
        candles(index), interval="5m",
        exchange_timezone="Asia/Kolkata"
    )
    assert report.duplicate_count == 1
    assert not report.valid


def test_missing_candles_use_expected_schedule():
    expected = pd.date_range(
        "2026-11-12 09:15", periods=3, freq="5min"
    )
    actual = expected.delete(1)
    report = assess_candle_quality(
        candles(actual), interval="5m",
        expected_index=expected,
        exchange_timezone="Asia/Kolkata",
    )
    assert report.missing_count == 1
    assert not report.valid


def test_stale_data_is_detected():
    index = pd.date_range(
        "2026-11-12 09:15", periods=2, freq="5min"
    )
    report = assess_candle_quality(
        candles(index), interval="5m",
        now="2026-11-12 10:00:00+05:30",
        max_staleness="10min",
        exchange_timezone="Asia/Kolkata",
    )
    assert report.stale is True
    assert not report.valid


def test_naive_timestamp_uses_exchange_timezone():
    index = pd.date_range(
        "2026-11-12 09:15", periods=1, freq="5min"
    )
    report = assess_candle_quality(
        candles(index), interval="5m",
        exchange_timezone="Asia/Kolkata",
    )
    assert report.latest_timestamp_utc == "2026-11-12T03:45:00+00:00"


def test_non_datetime_index_is_rejected():
    frame = candles(pd.Index([1, 2]))
    with pytest.raises(TypeError):
        assess_candle_quality(frame, interval="1d")
