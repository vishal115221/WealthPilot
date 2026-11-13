import pandas as pd
import pytest

from scanner.evaluation import evaluate_scanner_history


def _prices(rows=180, start=100.0, daily_return=0.002):
    closes = []
    value = start
    for _ in range(rows):
        value *= 1 + daily_return
        closes.append(value)
    return pd.DataFrame({
        "Open": [value * 0.999 for value in closes],
        "High": [value * 1.005 for value in closes],
        "Low": [value * 0.995 for value in closes],
        "Close": closes,
        "Volume": [100_000] * rows,
    }, index=pd.bdate_range("2025-01-01", periods=rows))


def test_evaluation_uses_next_session_open_and_deducts_costs():
    prices = _prices()
    result = evaluate_scanner_history(
        prices, horizons=(5,), round_trip_cost_bps=20
    )
    first = result["events"].iloc[0]
    assert first["entry_date"] > first["signal_date"]
    expected_exit_date = prices.index[
        prices.index.get_loc(first["entry_date"]) + 5
    ]
    assert first["exit_date"] == expected_exit_date
    assert first["entry_price"] == pytest.approx(
        prices.loc[first["entry_date"], "Open"]
    )
    assert first["net_return_pct"] == pytest.approx(
        first["gross_return_pct"] - 0.2
    )


def test_evaluation_returns_score_bands_and_threshold_simulation():
    result = evaluate_scanner_history(_prices(), horizons=(5, 10))
    assert set(result["score_bands"]["horizon_days"]) == {5, 10}
    assert len(result["score_bands"]) == 10
    assert len(result["threshold_simulation"]) == 2
    assert result["event_count"] > 0


def test_evaluation_aligns_benchmark_to_same_entry_and_exit_dates():
    prices = _prices()
    benchmark = _prices(start=200, daily_return=0.001)
    result = evaluate_scanner_history(
        prices, benchmark, horizons=(5,)
    )
    assert result["events"]["benchmark_return_pct"].notna().any()


def test_evaluation_rejects_invalid_inputs():
    with pytest.raises(ValueError, match="non-negative"):
        evaluate_scanner_history(_prices(), horizons=(5,), round_trip_cost_bps=-1)
    with pytest.raises(ValueError, match="positive integers"):
        evaluate_scanner_history(_prices(), horizons=(0,))


def test_overlapping_score_band_events_do_not_claim_portfolio_drawdown():
    result = evaluate_scanner_history(_prices(), horizons=(5,))
    assert "max_drawdown_pct" not in result["score_bands"].columns
    assert "trade_sequence_drawdown_pct" in result["threshold_simulation"].columns
