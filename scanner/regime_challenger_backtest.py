"""Predefined regime-specific daily strategy challengers for Strategy Lab.

Both evaluators are deterministic, use completed daily candles, enter at the
next session open, and are research-only. They accept a market-regime map
created from benchmark candles available on or before each signal date.
"""
from config.capabilities import require_capability
from __future__ import annotations

import math
import pandas as pd

from scanner.indicators import add_indicators


def _validate(prices: pd.DataFrame, holding_sessions: int, round_trip_cost_bps: float):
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
    rolling_mean = data["Close"].rolling(20).mean()
    rolling_std = data["Close"].rolling(20).std(ddof=0)
    data["BB_LOWER"] = rolling_mean - 2.0 * rolling_std
    return data


def _regime_for(market_regimes, date):
    if not isinstance(market_regimes, dict):
        return None
    return market_regimes.get(pd.Timestamp(date).date().isoformat())


def _run(prices, *, symbol, round_trip_cost_bps, holding_sessions,
    require_capability("research.backtesting")
    require_capability("strategy.swing")
         market_regimes, family, entry_start=None):
    data = _validate(prices, holding_sessions, round_trip_cost_bps)
    trades, rejected = [], {}
    next_available = 0

    def reject(reason):
        rejected[reason] = rejected.get(reason, 0) + 1

    first_entry = int(data.index.searchsorted(pd.Timestamp(entry_start), side="left")) if entry_start is not None else 121
    first_signal = max(120, first_entry - 1)
    for i in range(first_signal, len(data) - 1):
        if i < next_available:
            continue
        row = data.iloc[i]
        signal_date = data.index[i]
        regime = _regime_for(market_regimes, signal_date)
        if regime is None:
            reject("MARKET_REGIME_UNAVAILABLE")
            continue
        needed = ("ATR_14", "SMA_20", "SMA_50", "RSI_14")
        if any(pd.isna(row.get(key)) for key in needed):
            reject("INDICATORS_UNAVAILABLE")
            continue

        close, atr = float(row["Close"]), float(row["ATR_14"])
        sma20, sma50, rsi = float(row["SMA_20"]), float(row["SMA_50"]), float(row["RSI_14"])
        if not math.isfinite(atr) or atr <= 0:
            reject("INVALID_ATR")
            continue

        if family == "bull_breakout":
            prior_high = float(data["High"].iloc[max(0, i - 20):i].max())
            volume_avg = pd.to_numeric(data["Volume"].iloc[i - 20:i], errors="coerce").mean()
            volume = float(row["Volume"]) if pd.notna(row["Volume"]) else 0.0
            if regime != "BULL_TREND":
                reject("MARKET_REGIME_FILTER")
                continue
            if not (close > prior_high and close > sma20 > sma50):
                reject("BREAKOUT_OR_TREND_FILTER")
                continue
            if not (pd.notna(volume_avg) and volume_avg > 0 and volume >= 1.5 * float(volume_avg)):
                reject("VOLUME_CONFIRMATION")
                continue
            stop_distance = 2.0 * atr
            target_multiple = 2.0
            exit_mode = "barrier"
        else:
            lower_band = float(row["BB_LOWER"]) if pd.notna(row.get("BB_LOWER")) else float("nan")
            if regime != "SIDEWAYS":
                reject("MARKET_REGIME_FILTER")
                continue
            if not (math.isfinite(lower_band) and close < lower_band and rsi < 35):
                reject("OVERSOLD_MEAN_REVERSION_FILTER")
                continue
            stop_distance = 1.5 * atr
            target_multiple = None
            exit_mode = "mean_reversion"

        entry_i = i + 1
        entry = float(data["Open"].iloc[entry_i])
        stop = entry - stop_distance
        if not math.isfinite(entry) or entry <= 0 or stop <= 0:
            reject("INVALID_NEXT_OPEN_OR_STOP")
            continue
        target = entry + target_multiple * stop_distance if target_multiple else None
        last_i = min(len(data) - 1, entry_i + holding_sessions - 1)
        exit_price, exit_i, exit_reason = float(data["Close"].iloc[last_i]), last_i, "TIME_EXIT"
        for j in range(entry_i, last_i + 1):
            bar = data.iloc[j]
            op, low, high, bar_close = map(float, (bar["Open"], bar["Low"], bar["High"], bar["Close"]))
            # Conservative stop-first ordering for ambiguous daily OHLC bars.
            if low <= stop:
                exit_price = min(stop, op) if op < stop else stop
                exit_i, exit_reason = j, "STOP_LOSS"
                break
            if exit_mode == "barrier" and high >= target:
                exit_price, exit_i, exit_reason = target, j, "TARGET_2"
                break
            if exit_mode == "mean_reversion" and bar_close >= float(data["SMA_20"].iloc[j]):
                exit_price, exit_i, exit_reason = bar_close, j, "MEAN_REVERSION_EXIT"
                break

        gross = (exit_price / entry - 1.0) * 100.0
        net = gross - float(round_trip_cost_bps) / 100.0
        trades.append({
            "symbol": symbol, "signal_date": signal_date,
            "entry_date": data.index[entry_i], "exit_date": data.index[exit_i],
            "entry_price": round(entry, 2), "stop_loss": round(stop, 2),
            "target_1": None, "target_2": round(target, 2) if target else None,
            "exit_price": round(exit_price, 2), "exit_reason": exit_reason,
            "target_1_hit": False, "target_1_date": None,
            "target_2_hit": exit_reason == "TARGET_2",
            "gross_return_pct": round(gross, 4), "net_return_pct": round(net, 4),
            "holding_sessions": exit_i - entry_i + 1, "score": 0,
            "score_coverage": "N/A", "market_regime": regime,
        })
        next_available = exit_i + 1

    trade_frame = pd.DataFrame(trades)
    returns = trade_frame["net_return_pct"].astype(float) if not trade_frame.empty else pd.Series(dtype=float)
    winners, losers = returns[returns > 0], returns[returns < 0]
    gross_loss = abs(float(losers.sum()))
    return {
        "symbol": symbol, "date_start": str(data.index[0].date()),
        "date_end": str(data.index[-1].date()), "holding_sessions": holding_sessions,
        "round_trip_cost_bps": float(round_trip_cost_bps),
        "summary": {
            "trades": len(returns),
            "win_rate_pct": round(len(winners) / len(returns) * 100, 2) if len(returns) else None,
            "expectancy_per_trade_pct": round(float(returns.mean()), 4) if len(returns) else None,
            "profit_factor": round(float(winners.sum()) / gross_loss, 4) if gross_loss else None,
        },
        "trades": trade_frame, "eligible_trade_count": len(trade_frame),
        "rejection_counts": pd.DataFrame([{"reason": k, "count": v} for k, v in sorted(rejected.items())]),
        "skipped_overlapping_signals": 0,
        "methodology": (
            "Bull breakout: benchmark BULL_TREND, close above prior 20-session high, "
            "close>SMA20>SMA50 and volume >=1.5x prior 20-session average; next-open entry, "
            "2 ATR stop, 2R target. Sideways mean reversion: benchmark SIDEWAYS, close below "
            "lower 20-session Bollinger band and RSI14<35; next-open entry, 1.5 ATR stop, "
            "exit on close at/above SMA20 or time limit. Stop wins same-bar ambiguity. "
            "Round-trip costs deducted. Research only."
        ),
    }


def evaluate_bull_breakout_history(prices, *, symbol="SYMBOL",
        round_trip_cost_bps=20.0, holding_sessions=20, market_regimes=None, entry_start=None):
    """Evaluate the predeclared bull-market 20-session high breakout."""
    return _run(prices, symbol=symbol, round_trip_cost_bps=round_trip_cost_bps,
                holding_sessions=holding_sessions, market_regimes=market_regimes,
                family="bull_breakout", entry_start=entry_start)


def evaluate_sideways_mean_reversion_history(prices, *, symbol="SYMBOL",
        round_trip_cost_bps=20.0, holding_sessions=10, market_regimes=None, entry_start=None):
    """Evaluate the predeclared sideways-market lower-band mean reversion."""
    return _run(prices, symbol=symbol, round_trip_cost_bps=round_trip_cost_bps,
                holding_sessions=holding_sessions, market_regimes=market_regimes,
                family="sideways_mean_reversion", entry_start=entry_start)
