
import pandas as pd
import pytest

import backtesting.engine as engine
from config.capabilities import (
    set_capability_enabled, require_capability as real_require_capability,
    CapabilityDisabledError,
)


def sample_prices():
    return pd.DataFrame(
        {
            "Open": [100, 110, 120, 130],
            "Close": [105, 115, 125, 135],
            "Signal": [1, 0, -1, 0],
        },
        index=pd.date_range("2025-01-01", periods=4, freq="B"),
    )


def fake_strategy(prices):
    return prices.copy()


def test_entry_executes_at_next_candle_open(monkeypatch):
    monkeypatch.setattr(engine, "generate_signals", fake_strategy)

    result = engine.run_backtest(
        sample_prices(),
        initial_capital=10_000,
        fee_rate=0,
    )

    # Signal on candle 1 enters at candle 2's Open = 110.
    # Quantity = 10,000 / 110.
    # Equity at candle 2's Close = 115.
    expected_equity = (10_000 / 110) * 115

    assert result["equity_curve"].iloc[0] == pytest.approx(
        expected_equity
    )


def test_exit_executes_at_next_candle_open(monkeypatch):
    monkeypatch.setattr(engine, "generate_signals", fake_strategy)

    result = engine.run_backtest(
        sample_prices(),
        initial_capital=10_000,
        fee_rate=0,
    )

    # Entry at 110, exit at the next candle's Open = 130.
    expected_final = (10_000 / 110) * 130

    assert result["final_equity"] == pytest.approx(expected_final)
    assert result["trade_events"] == 2


def test_transaction_fees_reduce_final_equity(monkeypatch):
    monkeypatch.setattr(engine, "generate_signals", fake_strategy)

    without_fees = engine.run_backtest(
        sample_prices(), 10_000, fee_rate=0
    )
    with_fees = engine.run_backtest(
        sample_prices(), 10_000, fee_rate=0.001
    )

    assert with_fees["final_equity"] < without_fees["final_equity"]


def test_invalid_capital_is_rejected():
    with pytest.raises(ValueError):
        engine.run_backtest(sample_prices(), initial_capital=0)


def test_invalid_fee_rate_is_rejected():
    with pytest.raises(ValueError):
        engine.run_backtest(sample_prices(), fee_rate=1)


def test_missing_open_column_is_rejected(monkeypatch):
    prices = sample_prices().drop(columns=["Open"])
    monkeypatch.setattr(engine, "generate_signals", fake_strategy)

    with pytest.raises(ValueError, match="Missing required"):
        engine.run_backtest(prices)



def test_backtesting_capability_blocks_engine(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("research.backtesting", False, db_path=capability_db)
    monkeypatch.setattr(
        engine, "require_capability",
        lambda capability_id: real_require_capability(capability_id, db_path=capability_db),
    )
    monkeypatch.setattr(engine, "generate_signals", fake_strategy)

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        engine.run_backtest(sample_prices())
