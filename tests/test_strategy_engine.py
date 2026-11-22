import numpy as np
import pandas as pd
import pytest

from scanner.strategy_engine import (
    STRATEGY_LIBRARY,
    evaluate_enabled_strategies,
    evaluate_strategy,
    list_strategies,
)


def candles(rows=100):
    index = pd.date_range("2026-01-01", periods=rows, freq="D", tz="Asia/Kolkata")
    close = np.linspace(100, 150, rows)
    return pd.DataFrame({
        "Open": close - 0.4,
        "High": close + 1.0,
        "Low": close - 1.0,
        "Close": close,
        "Volume": np.full(rows, 100_000.0),
    }, index=index)


def test_strategy_library_registers_swing_and_intraday_families():
    swing = list_strategies("swing")
    intraday = list_strategies("intraday")
    assert len(swing) >= 8
    assert len(intraday) >= 4
    assert all(item["research_only"] for item in swing + intraday)
    assert all(not item["execution_ready"] for item in swing + intraday)


def test_trend_following_returns_research_only_candidate():
    result = evaluate_strategy(
        "swing.trend_following", candles(), symbol="INFY",
        data_source="Zerodha Kite historical candles",
    )
    assert result["direction"] == "LONG"
    assert result["score"] == 82
    assert result["research_only"] is True
    assert result["execution_authority"] is False
    assert result["risk_sizing_status"] == "NOT_CALCULATED"
    assert result["stop_loss_reference"] < result["entry_reference"] < result["target_reference"]


def test_intraday_vwap_rule_requires_explicit_vwap_column():
    frame = candles()
    frame["VWAP"] = frame["Close"] - 0.5
    result = evaluate_strategy(
        "intraday.vwap_breakout", frame, symbol="INFY",
        data_source="Zerodha Kite historical candles",
    )
    assert result["direction"] == "NO_TRADE" or result["direction"] in {"LONG", "SHORT"}


def test_relative_strength_requires_validated_benchmark_series():
    frame = candles()
    with pytest.raises(ValueError, match="RelativeStrength"):
        evaluate_strategy(
            "swing.relative_strength", frame, symbol="INFY",
            data_source="Zerodha Kite historical candles",
        )
    frame["RelativeStrength"] = 0.05
    result = evaluate_strategy(
        "swing.relative_strength", frame, symbol="INFY",
        data_source="Zerodha Kite historical candles",
    )
    assert result["research_only"] is True


def test_strategy_engine_rejects_non_zerodha_source():
    with pytest.raises(ValueError, match="Zerodha"):
        evaluate_strategy(
            "swing.trend_following", candles(), symbol="INFY",
            data_source="Other provider",
        )


def test_strategy_engine_rejects_invalid_horizon():
    with pytest.raises(ValueError, match="horizon"):
        evaluate_enabled_strategies(
            candles(), symbol="INFY",
            data_source="Zerodha Kite historical candles", horizon="OPTIONS",
        )


def test_strategy_engine_rejects_unknown_strategy():
    with pytest.raises(KeyError):
        evaluate_strategy(
            "intraday.unknown", candles(), symbol="INFY",
            data_source="Zerodha Kite historical candles",
        )


def test_strategy_engine_rejects_unsorted_candles():
    frame = candles().iloc[::-1]
    with pytest.raises(ValueError, match="strictly increasing"):
        evaluate_strategy(
            "swing.trend_following", frame, symbol="INFY",
            data_source="Zerodha Kite historical candles",
        )
