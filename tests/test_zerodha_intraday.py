from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from data.zerodha_intraday import fetch_intraday_candles


IST = ZoneInfo("Asia/Kolkata")


class FakeKite:
    def __init__(self, candles):
        self.candles = candles
        self.request = None

    def historical_data(self, **kwargs):
        self.request = kwargs
        return self.candles


def sample_candles():
    return [
        {
            "date": datetime(2026, 11, 13, 9, 15, tzinfo=IST),
            "open": 100, "high": 103, "low": 99, "close": 102,
            "volume": 1200,
        },
        {
            "date": datetime(2026, 11, 13, 9, 20, tzinfo=IST),
            "open": 102, "high": 104, "low": 101, "close": 103,
            "volume": 1500,
        },
    ]


def test_fetches_and_normalizes_five_minute_candles():
    client = FakeKite(sample_candles())
    now = datetime(2026, 11, 13, 10, 0, tzinfo=IST)

    result = fetch_intraday_candles(
        client, "408065", interval="5 minutes", lookback_days=5, now=now
    )

    assert client.request["instrument_token"] == 408065
    assert client.request["interval"] == "5minute"
    assert client.request["from_date"] == datetime(2026, 11, 8, 10, 0, tzinfo=IST)
    assert client.request["to_date"] == now
    assert client.request["continuous"] is False
    assert list(result.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert len(result) == 2
    assert result.iloc[-1]["Close"] == 103


@pytest.mark.parametrize(
    "interval,days,api_interval",
    [
        ("1 minute", 2, "minute"),
        ("5 minutes", 10, "5minute"),
        ("15 minutes", 20, "15minute"),
    ],
)
def test_supports_documented_intraday_intervals(interval, days, api_interval):
    client = FakeKite(sample_candles())
    fetch_intraday_candles(
        client, 408065, interval=interval, lookback_days=days,
        now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
    )
    assert client.request["interval"] == api_interval


def test_rejects_unsupported_interval_and_excessive_lookback():
    client = FakeKite(sample_candles())
    with pytest.raises(ValueError, match="Unsupported interval"):
        fetch_intraday_candles(client, 408065, interval="2 minutes")
    with pytest.raises(ValueError, match="lookback"):
        fetch_intraday_candles(
            client, 408065, interval="1 minute", lookback_days=31
        )


def test_rejects_invalid_token_and_empty_response():
    with pytest.raises(ValueError, match="instrument token"):
        fetch_intraday_candles(FakeKite(sample_candles()), "bad")
    with pytest.raises(ValueError, match="no intraday candles"):
        fetch_intraday_candles(FakeKite([]), 408065)


def test_rejects_invalid_ohlc_from_provider():
    invalid = sample_candles()
    invalid[0]["high"] = 98
    with pytest.raises(ValueError, match="High"):
        fetch_intraday_candles(FakeKite(invalid), 408065)
