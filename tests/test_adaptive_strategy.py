import numpy as np
import pandas as pd

from scanner.adaptive_strategy import (
    classify_market_regime,
    rank_adaptive_candidates,
)


def _market_frame(kind="up", rows=100):
    index = pd.date_range("2026-01-01", periods=rows, freq="D", tz="Asia/Kolkata")
    if kind == "up":
        close = np.linspace(100, 180, rows)
    elif kind == "down":
        close = np.linspace(180, 100, rows)
    else:
        close = np.full(rows, 100.0)
    return pd.DataFrame({
        "Open": close, "High": close * 1.01,
        "Low": close * 0.99, "Close": close,
    }, index=index)


def _candidate(symbol, strategy_id, score):
    signal = type("Signal", (), {
        "direction": "LONG", "score": score, "symbol": symbol,
    })()
    return {"signal": signal, "strategy_id": strategy_id}


def test_classifies_bullish_trend_from_completed_daily_candles():
    result = classify_market_regime(_market_frame("up"))
    assert result["regime"] == "TRENDING_BULLISH"
    assert result["research_only"] is True


def test_classifies_bearish_trend_from_completed_daily_candles():
    result = classify_market_regime(_market_frame("down"))
    assert result["regime"] == "TRENDING_BEARISH"


def test_requires_minimum_market_history():
    result = classify_market_regime(_market_frame(rows=30))
    assert result["regime"] == "UNCLASSIFIED"
    assert result["confidence"] == 0


def test_adaptive_rank_preserves_base_score_and_applies_regime_prior():
    candidates = [
        _candidate("ABC", "swing.trend_following", 80),
        _candidate("XYZ", "swing.mean_reversion", 80),
    ]
    result = rank_adaptive_candidates(
        candidates, {"regime": "TRENDING_BULLISH"}
    )
    assert result[0]["strategy_id"] == "swing.trend_following"
    assert result[0]["base_score"] == 80
    assert result[0]["adaptive_score"] > result[1]["adaptive_score"]


def test_performance_evidence_is_ignored_below_minimum_sample():
    candidate = _candidate("ABC", "swing.trend_following", 80)
    baseline = rank_adaptive_candidates(
        [candidate], {"regime": "SIDEWAYS"}
    )[0]
    insufficient = rank_adaptive_candidates(
        [candidate], {"regime": "SIDEWAYS"},
        strategy_performance={
            "swing.trend_following": {
                "out_of_sample_trades": 10,
                "out_of_sample_profit_factor": 3.0,
                "out_of_sample_expectancy_r": 1.0,
            }
        },
    )[0]
    assert insufficient["historical_performance_multiplier"] == 1.0
    assert insufficient["adaptive_score"] == baseline["adaptive_score"]


def test_performance_evidence_is_bounded_and_requires_out_of_sample_metrics():
    candidate = _candidate("ABC", "swing.trend_following", 80)
    result = rank_adaptive_candidates(
        [candidate], {"regime": "SIDEWAYS"},
        strategy_performance={
            "swing.trend_following": {
                "out_of_sample_trades": 100,
                "out_of_sample_profit_factor": 10.0,
                "out_of_sample_expectancy_r": 5.0,
            }
        },
    )[0]
    assert result["historical_performance_multiplier"] <= 1.2
