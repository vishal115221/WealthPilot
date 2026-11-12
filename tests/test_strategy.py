import pandas as pd
from strategies.moving_average_rsi import generate_signals


def test_strategy_returns_signal_column():
    dates = pd.date_range("2024-01-01", periods=100, freq="B")
    prices = pd.DataFrame({
        "Open": range(100, 200),
        "High": range(101, 201),
        "Low": range(99, 199),
        "Close": range(100, 200),
        "Volume": [1000] * 100,
    }, index=dates)
    result = generate_signals(prices)
    assert "Signal" in result.columns
    assert set(result["Signal"].unique()).issubset({-1, 0, 1})
