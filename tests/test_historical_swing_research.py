import pandas as pd

from scanner.historical_swing_research import run_historical_swing_baseline


class HistoricalProvider:
    name = "test-historical-provider"

    def get_historical_candles(self, symbol, period="5y", interval="1d"):
        rows = 300
        dates = pd.bdate_range("2023-01-02", periods=rows)
        # Smooth deterministic rising series with valid OHLCV.
        close = [100 + index * 0.1 for index in range(rows)]
        return pd.DataFrame({
            "Open": close,
            "High": [value + 1 for value in close],
            "Low": [value - 1 for value in close],
            "Close": close,
            "Volume": [10000] * rows,
        }, index=dates)


def test_historical_baseline_runner_connects_data_and_portfolio_backtest():
    result = run_historical_swing_baseline(
        HistoricalProvider(),
        ["RELIANCE", "TCS"],
        minimum_candles=252,
        initial_capital=60000,
    )
    assert result["strategy"] == "CURRENT_SWING_BASELINE"
    assert result["provider"] == "test-historical-provider"
    assert result["loaded_symbols"] == ["RELIANCE", "TCS"]
    assert result["portfolio"]["summary"]["initial_capital"] == 60000
    assert result["config"]["benchmark_symbol"] == "^NSEI"
    assert result["research_only"] is True
    assert result["execution_performed"] is False
    assert "not a candidate-versus-baseline" in result["interpretation_warning"]


def test_historical_baseline_runner_records_market_data_coverage():
    result = run_historical_swing_baseline(
        HistoricalProvider(), ["INFY"], minimum_candles=252
    )
    assert result["data_manifest"]["INFY"]["rows"] == 300
    assert result["data_manifest"]["^NSEI"]["rows"] == 300
    assert result["config"]["symbols"] == ["INFY"]
