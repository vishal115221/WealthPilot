import pandas as pd
import pytest

from scanner.walk_forward import walk_forward_validate


def _prices(rows=240):
    close = []
    value = 100.0
    for i in range(rows):
        value *= 1.0015 if (i // 35) % 2 == 0 else 0.9995
        close.append(value)
    return pd.DataFrame(
        {
            "Open": [value * 0.999 for value in close],
            "High": [value * 1.006 for value in close],
            "Low": [value * 0.994 for value in close],
            "Close": close,
            "Volume": [100_000 + (i % 7) * 5_000 for i in range(rows)],
        },
        index=pd.bdate_range("2024-01-01", periods=rows),
    )


def _run(**overrides):
    args = {
        "prices": _prices(),
        "symbol": "TEST.NS",
        "horizon": 5,
        "round_trip_cost_bps": 20,
        "train_sessions": 100,
        "test_sessions": 30,
        "step_sessions": 30,
        "thresholds": (0,),
        "minimum_training_trades": 1,
    }
    args.update(overrides)
    return walk_forward_validate(**args)


def test_walk_forward_builds_rolling_folds_and_reports_out_of_sample_metrics():
    result = _run()
    assert result["fold_count"] >= 3
    assert result["tested_fold_count"] >= 1
    assert len(result["folds"]) == result["fold_count"]
    assert "profit_factor" in result["out_of_sample_summary"]
    assert "trade_sequence_drawdown_pct" in result["out_of_sample_summary"]


def test_training_and_test_windows_are_chronological_and_disjoint():
    result = _run()
    for fold in result["folds"].to_dict("records"):
        assert fold["train_end"] < fold["test_start"]
        assert fold["selected_threshold"] == 0 or pd.isna(fold["selected_threshold"])


def test_insufficient_training_trades_are_not_reported_as_tested():
    result = _run(minimum_training_trades=10_000)
    assert result["tested_fold_count"] == 0
    assert set(result["folds"]["test_status"]) == {"INSUFFICIENT_TRAINING_TRADES"}
    assert result["out_of_sample_summary"]["trades"] == 0


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"horizon": 0}, "horizon"),
        ({"train_sessions": 0}, "train_sessions"),
        ({"test_sessions": 0}, "test_sessions"),
        ({"step_sessions": 0}, "step_sessions"),
        ({"step_sessions": 20}, "at least test_sessions"),
        ({"minimum_training_trades": 0}, "minimum_training_trades"),
        ({"thresholds": ()}, "thresholds"),
        ({"thresholds": (70, 70)}, "unique"),
        ({"round_trip_cost_bps": -1}, "non-negative"),
    ],
)
def test_walk_forward_rejects_invalid_parameters(overrides, message):
    with pytest.raises(ValueError, match=message):
        _run(**overrides)


def test_walk_forward_rejects_insufficient_history():
    with pytest.raises(ValueError, match="Insufficient history"):
        _run(prices=_prices(120))
