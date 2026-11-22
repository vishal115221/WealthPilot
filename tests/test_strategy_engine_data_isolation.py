import numpy as np
import pandas as pd

from scanner.strategy_engine import evaluate_enabled_strategies


def test_missing_input_for_one_strategy_does_not_block_other_rules(tmp_path):
    index = pd.date_range("2026-01-01", periods=100, freq="D")
    close = np.linspace(100, 150, 100)
    frame = pd.DataFrame({
        "Open": close - 0.4,
        "High": close + 1,
        "Low": close - 1,
        "Close": close,
        "Volume": 100_000,
    }, index=index)
    rows = evaluate_enabled_strategies(
        frame,
        symbol="INFY",
        data_source="Zerodha Kite historical candles",
        horizon="SWING",
        preference_db_path=tmp_path / "strategies.db",
        capability_db_path=tmp_path / "capabilities.db",
    )
    by_id = {item["strategy_id"]: item for item in rows}
    assert by_id["swing.trend_following"]["direction"] == "LONG"
    assert by_id["swing.relative_strength"]["evaluation_status"] == "DATA_UNAVAILABLE"
    assert "RelativeStrength" in by_id["swing.relative_strength"]["error"]
