import numpy as np
import pandas as pd

from scanner.opportunity_pipeline import (
    add_intraday_strategy_features,
    scan_zerodha_strategy_universe,
)


def test_intraday_features_use_session_vwap_and_prior_session_levels():
    first_day = pd.date_range(
        "2026-11-19 09:15", periods=60, freq="5min", tz="Asia/Kolkata"
    )
    second_day = pd.date_range(
        "2026-11-20 09:15", periods=60, freq="5min", tz="Asia/Kolkata"
    )
    index = first_day.append(second_day)
    close = np.linspace(100, 112, len(index))
    frame = pd.DataFrame({
        "Open": close - 0.2,
        "High": close + 1,
        "Low": close - 1,
        "Close": close,
        "Volume": 1000,
    }, index=index)
    enriched = add_intraday_strategy_features(frame)
    assert enriched["VWAP"].notna().all()
    second_session = enriched.loc["2026-11-20"]
    assert second_session["PriorDayHigh"].iloc[0] == enriched.iloc[:60]["High"].max()
    assert second_session["PriorDayLow"].iloc[0] == enriched.iloc[:60]["Low"].min()


def test_zerodha_universe_scanner_uses_injected_candle_fetcher(tmp_path):
    index = pd.date_range("2026-01-01", periods=100, freq="D", tz="Asia/Kolkata")
    close = np.linspace(100, 150, 100)
    frame = pd.DataFrame({
        "Open": close - 0.4,
        "High": close + 1,
        "Low": close - 1,
        "Close": close,
        "Volume": 100_000,
    }, index=index)
    calls = []

    def fetcher(symbol, period, interval):
        calls.append((symbol, period, interval))
        return frame

    result = scan_zerodha_strategy_universe(
        ["INFY", "TCS"],
        horizon="SWING",
        candle_fetcher=fetcher,
        preference_db_path=tmp_path / "strategies.db",
        capability_db_path=tmp_path / "capabilities.db",
    )
    assert calls == [("INFY", "6mo", "1d"), ("TCS", "6mo", "1d")]
    assert result["symbols_fetched"] == 2
    assert result["data_source"] == "Zerodha Kite historical candles"
    assert result["research_only"] is True
    assert result["approval_eligible"] is False
    assert result["execution_performed"] is False


def test_zerodha_universe_scanner_limits_symbols():
    import pytest

    with pytest.raises(ValueError, match="limited"):
        scan_zerodha_strategy_universe(
            [f"SYM{i}" for i in range(26)],
            horizon="SWING",
            candle_fetcher=lambda *args: None,
        )
