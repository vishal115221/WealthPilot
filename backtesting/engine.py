"""A deliberately simple daily, long-only, all-in/all-out backtest.

Assumptions: signals are generated on close and acted on at the next bar's close.
This is only a teaching baseline; it does not model intraday fills, taxes, slippage,
corporate actions beyond adjusted prices, liquidity, or broker-specific costs.
"""
import pandas as pd
from strategies.moving_average_rsi import generate_signals


def run_backtest(prices: pd.DataFrame, initial_capital: float = 50_000, fee_rate: float = 0.001) -> dict:
    if initial_capital <= 0:
        raise ValueError("initial_capital must be positive.")
    frame = generate_signals(prices).dropna(subset=["SMA_20", "SMA_50", "RSI_14"]).copy()
    if frame.empty:
        raise ValueError("Not enough history to calculate indicators.")
    cash = float(initial_capital)
    quantity = 0.0
    equity_values = []
    trades = 0
    previous_signal = 0

    for _, row in frame.iterrows():
        signal = int(row["Signal"])
        price = float(row["Close"])
        if signal == 1 and quantity == 0:
            quantity = (cash * (1 - fee_rate)) / price
            cash = 0.0
            trades += 1
        elif signal == -1 and quantity > 0:
            cash = quantity * price * (1 - fee_rate)
            quantity = 0.0
            trades += 1
        equity_values.append(cash + quantity * price)
        previous_signal = signal

    frame["Equity"] = equity_values
    final_equity = float(frame["Equity"].iloc[-1])
    total_return = (final_equity / initial_capital) - 1
    running_max = frame["Equity"].cummax()
    drawdown = (frame["Equity"] / running_max) - 1
    return {
        "initial_capital": float(initial_capital),
        "final_equity": final_equity,
        "total_return_pct": total_return * 100,
        "max_drawdown_pct": float(drawdown.min() * 100),
        "trade_events": trades,
        "equity_curve": frame["Equity"],
    }
