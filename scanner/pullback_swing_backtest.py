"""Deterministic daily 20-EMA pullback challenger for Strategy Lab.

Signals use completed daily candles only. A bullish reclaim after touching
the 20-EMA enters at the next session open. Research only; no broker orders.
"""
from config.capabilities import require_capability
from __future__ import annotations

import math
import pandas as pd

from scanner.indicators import add_indicators


def evaluate_pullback_swing_history(
    prices: pd.DataFrame,
    *,
    symbol: str = "SYMBOL",
    round_trip_cost_bps: float = 20.0,
    holding_sessions: int = 20,
    entry_start=None,
) -> dict:
    """Backtest a trend-filtered 20-EMA pullback with 2R target and 1.5 ATR stop."""
    require_capability("research.backtesting")
    require_capability("strategy.swing")
    if not isinstance(prices, pd.DataFrame):
        raise TypeError("prices must be a pandas DataFrame.")
    required = {"Open", "High", "Low", "Close", "Volume"}
    missing = required.difference(prices.columns)
    if missing:
        raise ValueError(f"prices is missing columns: {sorted(missing)}")
    if not isinstance(holding_sessions, int) or holding_sessions < 1:
        raise ValueError("holding_sessions must be a positive integer.")
    if not math.isfinite(float(round_trip_cost_bps)) or not 0 <= round_trip_cost_bps <= 500:
        raise ValueError("round_trip_cost_bps must be between 0 and 500.")
    frame = prices.copy().sort_index()
    if frame.empty or frame.index.has_duplicates:
        raise ValueError("prices must be non-empty with unique candle dates.")
    for column in required:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
    if (frame[["Open", "High", "Low", "Close"]] <= 0).any().any():
        raise ValueError("OHLC prices must be positive.")
    data = add_indicators(frame)
    trades = []
    rejections: dict[str, int] = {}
    next_available = 0

    def reject(reason: str) -> None:
        rejections[reason] = rejections.get(reason, 0) + 1

    for signal_index in range(50, len(data) - 1):
        if signal_index < next_available:
            continue
        row = data.iloc[signal_index]
        values = [row.get(key) for key in
                  ("EMA_20", "SMA_20", "SMA_50", "ATR_14", "RSI_14", "MACD_HIST")]
        if any(pd.isna(value) for value in values):
            reject("INDICATORS_UNAVAILABLE")
            continue
        close = float(row["Close"])
        opened = float(row["Open"])
        ema20 = float(row["EMA_20"])
        sma20 = float(row["SMA_20"])
        sma50 = float(row["SMA_50"])
        atr = float(row["ATR_14"])
        rsi = float(row["RSI_14"])
        macd_hist = float(row["MACD_HIST"])
        # Pullback-and-reclaim: today's low tests/touches EMA20, then the
        # completed candle closes above EMA20 and is bullish.
        if not (close > sma20 > sma50):
            reject("TREND_FILTER")
            continue
        if not (float(row["Low"]) <= ema20 and close > ema20 and close > opened):
            reject("NO_EMA20_RECLAIM")
            continue
        if not (45.0 <= rsi <= 65.0 and macd_hist > 0):
            reject("MOMENTUM_FILTER")
            continue
        if not math.isfinite(atr) or atr <= 0:
            reject("INVALID_ATR")
            continue

        entry_index = signal_index + 1
        entry = float(data["Open"].iloc[entry_index])
        if not math.isfinite(entry) or entry <= 0:
            reject("INVALID_NEXT_OPEN")
            continue
        stop = entry - 1.5 * atr
        risk = entry - stop
        target_1 = entry + risk
        target_2 = entry + 2.0 * risk
        if stop <= 0 or risk <= 0:
            reject("INVALID_STOP")
            continue

        last_index = min(len(data) - 1, entry_index + holding_sessions - 1)
        exit_price = float(data["Close"].iloc[last_index])
        exit_index = last_index
        exit_reason = "TIME_EXIT"
        target_1_hit = False
        target_2_hit = False
        for bar_index in range(entry_index, last_index + 1):
            bar = data.iloc[bar_index]
            bar_open = float(bar["Open"])
            bar_low = float(bar["Low"])
            bar_high = float(bar["High"])
            # Conservative: stop takes precedence if both barriers trade.
            if bar_low <= stop:
                exit_price = min(stop, bar_open) if bar_open < stop else stop
                exit_index = bar_index
                exit_reason = "STOP_LOSS"
                break
            if bar_high >= target_1:
                target_1_hit = True
            if bar_high >= target_2:
                target_2_hit = True
                exit_price = target_2
                exit_index = bar_index
                exit_reason = "TARGET_2"
                break

        gross_return = (exit_price / entry - 1.0) * 100.0
        net_return = gross_return - float(round_trip_cost_bps) / 100.0
        trades.append({
            "symbol": symbol,
            "signal_date": data.index[signal_index],
            "entry_date": data.index[entry_index],
            "exit_date": data.index[exit_index],
            "entry_price": round(entry, 2),
            "stop_loss": round(stop, 2),
            "target_1": round(target_1, 2),
            "target_2": round(target_2, 2),
            "exit_price": round(exit_price, 2),
            "exit_reason": exit_reason,
            "target_1_hit": target_1_hit,
            "target_1_date": data.index[exit_index] if target_1_hit else None,
            "target_2_hit": target_2_hit,
            "gross_return_pct": round(gross_return, 4),
            "net_return_pct": round(net_return, 4),
            "holding_sessions": exit_index - entry_index + 1,
            "score": 0,
            "score_coverage": "N/A",
        })
        next_available = exit_index + 1

    trade_frame = pd.DataFrame(trades)
    returns = trade_frame["net_return_pct"].astype(float) if not trade_frame.empty else pd.Series(dtype=float)
    winners = returns[returns > 0]
    losers = returns[returns < 0]
    gross_profit = float(winners.sum())
    gross_loss = abs(float(losers.sum()))
    equity = peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        equity *= 1.0 + float(value) / 100.0
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1.0)
    summary = {
        "trades": int(len(returns)),
        "win_rate_pct": round(len(winners) / len(returns) * 100, 2) if len(returns) else None,
        "expectancy_per_trade_pct": round(float(returns.mean()), 4) if len(returns) else None,
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else None,
        "compounded_trade_return_pct": round((equity - 1.0) * 100.0, 4) if len(returns) else None,
        "trade_sequence_drawdown_pct": round(max_drawdown * 100.0, 4) if len(returns) else None,
        "stop_loss_rate_pct": round((trade_frame["exit_reason"] == "STOP_LOSS").mean() * 100, 2) if len(returns) else None,
    }
    return {
        "symbol": symbol,
        "date_start": str(data.index[0].date()),
        "date_end": str(data.index[-1].date()),
        "holding_sessions": holding_sessions,
        "round_trip_cost_bps": float(round_trip_cost_bps),
        "summary": summary,
        "trades": trade_frame,
        "eligible_trade_count": len(trade_frame),
        "rejection_counts": pd.DataFrame(
            [{"reason": key, "count": value} for key, value in sorted(rejections.items())]
        ),
        "skipped_overlapping_signals": 0,
        "methodology": (
            "Completed daily candle must close above SMA20>SMA50 after its low touches "
            "EMA20, close bullish above EMA20, RSI14 is 45-65 and MACD histogram is positive. "
            "Enter next session open; stop is 1.5 ATR and target is 2R. Stop wins same-bar "
            "ambiguity. Time exit uses configured holding sessions. Round-trip cost is deducted."
        ),
    }
