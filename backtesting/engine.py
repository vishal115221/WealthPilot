
"""Daily, long-only backtesting engine.

Signals are generated using candle-close data and executed at the
following candle's open to avoid same-candle look-ahead bias.

This is a research baseline. It does not yet model slippage, taxes,
liquidity constraints, partial fills, or broker-specific charges.
"""

import pandas as pd

from strategies.moving_average_rsi import generate_signals
from config.capabilities import require_capability


def run_backtest(
    prices: pd.DataFrame,
    initial_capital: float = 50_000,
    fee_rate: float = 0.001,
) -> dict:
    """Run a long-only, all-in/all-out swing research backtest."""
    require_capability("research.backtesting")
    require_capability("strategy.swing")
    require_capability("strategy.swing")

    if initial_capital <= 0:
        raise ValueError("initial_capital must be positive.")

    if not 0 <= fee_rate < 1:
        raise ValueError("fee_rate must be between 0 (inclusive) and 1.")

    if not isinstance(prices, pd.DataFrame):
        raise TypeError("prices must be a pandas DataFrame.")

    required_columns = {"Open", "Close"}
    missing_columns = required_columns.difference(prices.columns)

    if missing_columns:
        raise ValueError(
            f"Missing required price columns: {sorted(missing_columns)}"
        )

    if prices.empty:
        raise ValueError("prices cannot be empty.")

    frame = generate_signals(prices).copy()

    required_signal_columns = {"Open", "Close", "Signal"}
    missing_signal_columns = required_signal_columns.difference(frame.columns)

    if missing_signal_columns:
        raise ValueError(
            f"Strategy output is missing columns: "
            f"{sorted(missing_signal_columns)}"
        )

    frame = frame.dropna(subset=["Open", "Close", "Signal"]).copy()

    if len(frame) < 2:
        raise ValueError(
            "At least two valid candles are required for next-open execution."
        )

    if (frame["Open"] <= 0).any() or (frame["Close"] <= 0).any():
        raise ValueError("Open and Close prices must be positive.")

    if not frame["Signal"].isin([-1, 0, 1]).all():
        raise ValueError("Signals must contain only -1, 0, or 1.")

    cash = float(initial_capital)
    quantity = 0.0
    trade_events = 0
    equity_values = []

    # A signal from candle i-1 is executed at candle i's open.
    for i in range(1, len(frame)):
        previous_signal = int(frame["Signal"].iloc[i - 1])
        execution_price = float(frame["Open"].iloc[i])
        closing_price = float(frame["Close"].iloc[i])

        # Enter long at the next candle's open.
        if previous_signal == 1 and quantity == 0:
            quantity = cash / (execution_price * (1 + fee_rate))
            cash = 0.0
            trade_events += 1

        # Exit long at the next candle's open.
        elif previous_signal == -1 and quantity > 0:
            cash = quantity * execution_price * (1 - fee_rate)
            quantity = 0.0
            trade_events += 1

        # Mark the portfolio to market at this candle's close.
        equity = cash + (quantity * closing_price)
        equity_values.append(equity)

    frame = frame.iloc[1:].copy()
    frame["Equity"] = equity_values

    equity_curve = frame["Equity"]
    final_equity = float(equity_curve.iloc[-1])

    total_return = (final_equity / initial_capital) - 1

    running_max = equity_curve.cummax()
    drawdown = (equity_curve / running_max) - 1

    return {
        "initial_capital": float(initial_capital),
        "final_equity": final_equity,
        "total_return_pct": total_return * 100,
        "max_drawdown_pct": float(drawdown.min() * 100),
        "trade_events": trade_events,
        "equity_curve": equity_curve,
    }
