import pandas as pd
import pytest

from scanner.historical_research_data import load_historical_research_dataset


class FakeProvider:
    name = "fake-provider"

    def __init__(self, failures=None, rows=300):
        self.failures = failures or set()
        self.rows = rows
        self.calls = []

    def get_historical_candles(self, symbol, period="6mo", interval="1d"):
        self.calls.append((symbol, period, interval))
        if symbol in self.failures:
            raise RuntimeError("provider unavailable")
        dates = pd.bdate_range("2023-01-02", periods=self.rows)
        return pd.DataFrame({
            "Open": [100.0] * self.rows,
            "High": [102.0] * self.rows,
            "Low": [99.0] * self.rows,
            "Close": [101.0] * self.rows,
            "Volume": [1000] * self.rows,
        }, index=dates)


def test_loader_returns_validated_stock_and_benchmark_history():
    provider = FakeProvider()
    result = load_historical_research_dataset(
        provider, ["reliance", "TCS"], minimum_candles=252
    )
    assert set(result["histories"]) == {"RELIANCE", "TCS"}
    assert len(result["benchmark"]) == 300
    assert result["benchmark_symbol"] == "^NSEI"
    assert result["research_only"] is True
    assert result["execution_performed"] is False
    assert result["manifest"]["RELIANCE"]["rows"] == 300


def test_loader_fails_closed_when_requested_symbol_is_missing():
    provider = FakeProvider(failures={"TCS"})
    with pytest.raises(ValueError, match="TCS"):
        load_historical_research_dataset(
            provider, ["RELIANCE", "TCS"], minimum_candles=252
        )


def test_loader_can_explicitly_allow_partial_universe():
    provider = FakeProvider(failures={"TCS"})
    result = load_historical_research_dataset(
        provider, ["RELIANCE", "TCS"], minimum_candles=252,
        allow_partial_universe=True,
    )
    assert result["loaded_symbols"] == ["RELIANCE"]
    assert result["missing_symbols"] == ["TCS"]


def test_loader_always_requires_benchmark_history():
    provider = FakeProvider(failures={"^NSEI"})
    with pytest.raises(ValueError, match="Benchmark"):
        load_historical_research_dataset(
            provider, ["RELIANCE"], minimum_candles=252
        )


def test_loader_rejects_insufficient_history():
    with pytest.raises(ValueError, match="Only 100 valid candles"):
        load_historical_research_dataset(
            FakeProvider(rows=100), ["RELIANCE"], minimum_candles=252
        )


@pytest.mark.parametrize("symbols", [[], ["RELIANCE", "RELIANCE"], [""]])
def test_loader_validates_symbol_universe(symbols):
    with pytest.raises(ValueError):
        load_historical_research_dataset(FakeProvider(), symbols)
