from datetime import datetime, timedelta

import pandas as pd
import pytest

from data.yahoo_intraday import fetch_yahoo_intraday_candles


def sample_frame():
    index = pd.date_range(datetime(2026, 11, 13, 9, 15), periods=3, freq="5min")
    return pd.DataFrame(
        {
            "Open": [100, 101, 102],
            "High": [102, 103, 104],
            "Low": [99, 100, 101],
            "Close": [101, 102, 103],
            "Volume": [1000, 1200, 1400],
        },
        index=index,
    )


def test_fetches_and_normalizes_yahoo_five_minute_candles():
    calls = {}

    def downloader(symbol, **kwargs):
        calls["symbol"] = symbol
        calls.update(kwargs)
        return sample_frame()

    result = fetch_yahoo_intraday_candles(
        "RELIANCE.NS", interval="5 minutes", lookback_days=5,
        downloader=downloader,
    )

    assert calls["symbol"] == "RELIANCE.NS"
    assert calls["period"] == "5d"
    assert calls["interval"] == "5m"
    assert list(result.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert len(result) == 3
    assert result.iloc[-1]["Close"] == 103


@pytest.mark.parametrize(
    "interval,days,yahoo_interval",
    [
        ("1 minute", 2, "1m"),
        ("5 minutes", 10, "5m"),
        ("15 minutes", 20, "15m"),
    ],
)
def test_supported_intervals(interval, days, yahoo_interval):
    calls = {}

    def downloader(_symbol, **kwargs):
        calls.update(kwargs)
        return sample_frame()

    fetch_yahoo_intraday_candles(
        "TCS.NS", interval=interval, lookback_days=days,
        downloader=downloader,
    )
    assert calls["interval"] == yahoo_interval


def test_rejects_lookback_outside_yahoo_intraday_retention():
    with pytest.raises(ValueError, match="lookback"):
        fetch_yahoo_intraday_candles("RELIANCE.NS", interval="1 minute", lookback_days=8)


def test_rejects_empty_provider_response():
    with pytest.raises(ValueError, match="No market data"):
        fetch_yahoo_intraday_candles(
            "RELIANCE.NS", downloader=lambda *_args, **_kwargs: pd.DataFrame()
        )
