import pandas as pd
import pytest

import data.market_data as market_data_module
from config.capabilities import set_capability_enabled, require_capabilities as real_require_capabilities, CapabilityDisabledError

from data.market_data import fetch_history
from data.normalizer import normalize_ohlcv

def sample_frame():
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    return pd.DataFrame({
        "Open": [10, 11, 12],
        "High": [12, 13, 14],
        "Low": [9, 10, 11],
        "Close": [11, 12, 13],
        "Volume": [100, 200, 300],
    }, index=dates)

def test_normalizer_preserves_columns_and_sorts_rows():
    result = normalize_ohlcv(sample_frame().iloc[::-1], symbol="TEST")
    assert list(result.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert result.index.is_monotonic_increasing
    assert result.index.name == "Date"

def test_normalizer_rejects_missing_columns():
    with pytest.raises(ValueError, match="missing columns"):
        normalize_ohlcv(pd.DataFrame({"Close": [10]}), symbol="TEST")

def test_normalizer_rejects_empty_data():
    with pytest.raises(ValueError, match="No market data"):
        normalize_ohlcv(pd.DataFrame(), symbol="TEST")

def test_fetch_history_supports_injected_provider():
    class FakeProvider:
        name = "fake"

        def fetch_history(self, symbol, period="6mo", interval="1d"):
            assert (symbol, period, interval) == ("TEST", "1mo", "1d")
            return sample_frame()

    result = fetch_history(" TEST ", period="1mo", provider=FakeProvider())
    assert len(result) == 3
    assert result.iloc[-1]["Close"] == 13

def test_fetch_history_rejects_blank_symbol():
    with pytest.raises(ValueError, match="symbol is required"):
        fetch_history("   ")



def test_normalizer_returns_utc_aware_timestamps_for_naive_input():
    result = normalize_ohlcv(sample_frame(), symbol="TEST")
    assert str(result.index.tz) == "UTC"
    assert result.index[0] == pd.Timestamp("2024-01-01", tz="UTC")


def test_normalizer_converts_exchange_timezone_to_utc():
    frame = sample_frame()
    frame.index = frame.index.tz_localize("Asia/Kolkata")
    result = normalize_ohlcv(frame, symbol="TEST")
    assert str(result.index.tz) == "UTC"
    assert result.index[0] == pd.Timestamp("2023-12-31 18:30:00", tz="UTC")


def test_fetch_history_defaults_to_zerodha_provider(monkeypatch):
    calls = {}

    class FakeZerodhaProvider:
        def get_historical_candles(self, **kwargs):
            calls.update(kwargs)
            return sample_frame()

    monkeypatch.setattr(
        "data.market_data.ZerodhaMarketDataProvider",
        FakeZerodhaProvider,
    )
    result = fetch_history("INFY", period="6mo", interval="1d")

    assert len(result) == 3
    assert calls == {"symbol": "INFY", "period": "6mo", "interval": "1d"}



def test_disabled_india_market_blocks_history_before_provider_call(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("market.india", False, db_path=capability_db)
    calls = []

    monkeypatch.setattr(
        market_data_module, "require_capabilities",
        lambda capability_ids, **kwargs: real_require_capabilities(
            capability_ids, db_path=capability_db
        ),
    )

    class FakeProvider:
        def get_historical_candles(self, **kwargs):
            calls.append(kwargs)
            return sample_frame()

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        fetch_history("INFY", provider=FakeProvider())

    assert calls == []



def test_disabled_nse_cash_segment_blocks_history_facade(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("segment.nse_cash", False, db_path=capability_db)
    calls = []
    monkeypatch.setattr(
        market_data_module, "require_capabilities",
        lambda capability_ids, **kwargs: real_require_capabilities(
            capability_ids, db_path=capability_db
        ),
    )

    class FakeProvider:
        def get_historical_candles(self, **kwargs):
            calls.append(kwargs)
            return sample_frame()

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        fetch_history("INFY", provider=FakeProvider())

    assert calls == []
