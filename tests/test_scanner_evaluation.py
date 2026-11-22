import pandas as pd
import pytest

from scanner.evaluation import evaluate_scanner_history
import scanner.evaluation as evaluation_module
from config.capabilities import (
    set_capability_enabled, require_capability as real_require_capability,
    CapabilityDisabledError,
)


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



def test_threshold_summary_reports_expectancy_profit_factor_and_compounding():
    from scanner.evaluation import _summary

    result = _summary([2.0, -1.0, 3.0], include_sequence_drawdown=True)

    assert result["trades"] == 3
    assert result["expectancy_per_trade_pct"] == pytest.approx(1.333)
    assert result["profit_factor"] == pytest.approx(5.0)
    assert result["compounded_return_pct"] == pytest.approx(4.009)
    assert "trade_sequence_drawdown_pct" in result


def test_profit_factor_is_unavailable_when_there_are_no_losses():
    from scanner.evaluation import _summary

    result = _summary([1.0, 2.0, 3.0])

    assert result["profit_factor"] is None
    assert result["gross_loss_pct_sum"] == 0.0



def test_empty_trade_summary_has_consistent_metric_fields():
    from scanner.evaluation import _summary

    result = _summary([], include_sequence_drawdown=True)

    assert result["trades"] == 0
    assert result["expectancy_per_trade_pct"] is None
    assert result["profit_factor"] is None
    assert result["compounded_return_pct"] is None
    assert result["gross_profit_pct_sum"] == 0.0
    assert result["gross_loss_pct_sum"] == 0.0
    assert result["trade_sequence_drawdown_pct"] is None



def test_backtesting_capability_blocks_scanner_evaluation(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("research.backtesting", False, db_path=capability_db)
    monkeypatch.setattr(
        evaluation_module, "require_capability",
        lambda capability_id: real_require_capability(capability_id, db_path=capability_db),
    )

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        evaluate_scanner_history(_prices(), horizons=(5,))
