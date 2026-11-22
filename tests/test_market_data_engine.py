import pandas as pd
import pytest

import data.market_data_service as market_data_service
from data.market_data_service import get_historical_candles
from data.providers.base import validate_candles


class FakeProvider:
    name = "fake"

    def get_historical_candles(self, symbol, period="6mo", interval="1d"):
        index = pd.date_range("2025-01-01", periods=2, freq="D")
        return pd.DataFrame({
            "Open": [100, 101],
            "High": [103, 104],
            "Low": [99, 100],
            "Close": [102, 103],
            "Volume": [1000, 1200],
        }, index=index)


def test_service_returns_standard_candles():
    result = get_historical_candles("RELIANCE", provider=FakeProvider())
    assert list(result.columns) == [
        "Open", "High", "Low", "Close", "Volume"
    ]
    assert len(result) == 2
    assert result.index.name == "Date"


def test_service_defaults_to_zerodha(monkeypatch):
    calls = {}

    class FakeZerodhaProvider(FakeProvider):
        name = "zerodha_kite"

        def __init__(self):
            calls["initialized"] = True

    monkeypatch.setattr(
        market_data_service, "ZerodhaMarketDataProvider", FakeZerodhaProvider
    )
    result = get_historical_candles("RELIANCE")

    assert calls["initialized"] is True
    assert len(result) == 2


def test_service_rejects_blank_symbol():
    with pytest.raises(ValueError):
        get_historical_candles("  ", provider=FakeProvider())


def test_validation_rejects_invalid_candle():
    frame = pd.DataFrame({
        "Open": [100], "High": [98], "Low": [99],
        "Close": [100], "Volume": [10]
    }, index=pd.to_datetime(["2025-01-01"]))

    with pytest.raises(ValueError):
        validate_candles(frame)
