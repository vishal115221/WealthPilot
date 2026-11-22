"""Historical backtest for WealthPilot's rule-based daily swing setup.

Signals use only completed daily candles. Entries occur at the following
session open. Stop/target checks use subsequent OHLC bars; if stop and target
are both touched in one bar, the stop is assumed to occur first.
"""
from __future__ import annotations

import math
import pandas as pd

from scanner.scanner import score_latest_candle
from scanner.swing_trade_setup import build_swing_trade_setup
from config.capabilities import require_capability


def evaluate_swing_strategy_history(
    prices: pd.DataFrame,
    *,
    symbol: str = "SYMBOL",
    round_trip_cost_bps: float = 20.0,
    holding_sessions: int = 20,
    entry_start=None,
) -> dict:
    """Backtest the current swing eligibility rules and ATR-based exits.

    require_capability("research.backtesting")
    require_capability("strategy.swing")
    Target 1 is recorded as an interim milestone; Target 2 is the final profit
    exit. If neither stop nor Target 2 is reached, exit at the holding-period
    close. This is a research simulation, not a position-sized portfolio.
    """
    require_capability("strategy.swing")
    if not isinstance(prices, pd.DataFrame):
        raise TypeError("prices must be a pandas DataFrame.")
    required = {"Open", "High", "Low", "Close"}
    missing = required.difference(prices.columns)
    if missing:
        raise ValueError(f"prices is missing columns: {sorted(missing)}")
    if not isinstance(holding_sessions, int) or holding_sessions <= 0:
        raise ValueError("holding_sessions must be a positive integer.")
    if not math.isfinite(float(round_trip_cost_bps)) or not 0 <= round_trip_cost_bps <= 500:
        raise ValueError("round_trip_cost_bps must be between 0 and 500.")
    frame = prices.copy().sort_index()
    if frame.empty:
        raise ValueError("prices cannot be empty.")
    if frame.index.has_duplicates:
        raise ValueError("prices contains duplicate candle dates.")
    for col in required:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.dropna(subset=list(required))
    if (frame[list(required)] <= 0).any().any():
        raise ValueError("OHLC prices must be positive.")
    if len(frame) < 52:
        raise ValueError("At least 52 valid daily candles are required.")

    rejection_counts = {}
    trades = []
    skipped_overlap = 0
    next_available_index = 0

    first_entry_index = (
        int(frame.index.searchsorted(pd.Timestamp(entry_start), side="left"))
        if entry_start is not None else 51
    )
    first_signal_index = max(50, first_entry_index - 1)
    for signal_index in range(first_signal_index, len(frame) - 1):
        if signal_index < next_available_index:
            skipped_overlap += 1
            continue
        history = frame.iloc[: signal_index + 1]
        try:
            scan = score_latest_candle(history, symbol)
            setup = build_swing_trade_setup(scan, round_trip_cost_bps=round_trip_cost_bps)
        except (ValueError, TypeError, IndexError, KeyError):
            continue

        status = setup.get("setup_status", "UNAVAILABLE")
        if status != "ELIGIBLE_FOR_PAPER_RISK_REVIEW":
            rejection_counts[status] = rejection_counts.get(status, 0) + 1
            continue

        entry_index = signal_index + 1
        entry_date = frame.index[entry_index]
        entry = float(frame["Open"].iloc[entry_index])
        atr = float(scan["atr14"])
        prior_low = scan.get("prior_20_low")
        if not math.isfinite(entry) or entry <= 0 or not math.isfinite(atr) or atr <= 0:
            rejection_counts["INVALID_NEXT_OPEN_OR_ATR"] = rejection_counts.get("INVALID_NEXT_OPEN_OR_ATR", 0) + 1
            continue

        atr_stop = entry - 2.0 * atr
        structure_stop = (
            float(prior_low) - 0.25 * atr
            if prior_low is not None and math.isfinite(float(prior_low)) and float(prior_low) > 0
            else None
        )
        valid_stops = [atr_stop]
        if structure_stop is not None and 0 < structure_stop < entry:
            valid_stops.append(structure_stop)
        stop = max(valid_stops)
        structural_risk_atr = (entry - structure_stop) / atr if structure_stop is not None and structure_stop < entry else None
        if stop == structure_stop and structural_risk_atr is not None and structural_risk_atr > 3.0:
            rejection_counts["NOT_ELIGIBLE_STOP_TOO_WIDE_AT_ENTRY"] = rejection_counts.get("NOT_ELIGIBLE_STOP_TOO_WIDE_AT_ENTRY", 0) + 1
            continue

        risk = entry - stop
        if risk <= 0:
            rejection_counts["INVALID_STOP_DISTANCE"] = rejection_counts.get("INVALID_STOP_DISTANCE", 0) + 1
            continue
        target_1 = entry + 1.5 * risk
        target_2 = entry + 2.5 * risk
        last_index = min(len(frame) - 1, entry_index + holding_sessions - 1)
        exit_price = float(frame["Close"].iloc[last_index])
        exit_index = last_index
        exit_reason = "TIME_EXIT"
        target_1_hit = False
        target_1_date = None
        target_2_hit = False

        for bar_index in range(entry_index, last_index + 1):
            bar = frame.iloc[bar_index]
            bar_open = float(bar["Open"])
            bar_high = float(bar["High"])
            bar_low = float(bar["Low"])
            # Conservative intrabar ordering: a stop wins if both barriers
            # are touched in the same daily candle.
            if bar_low <= stop:
                exit_price = min(stop, bar_open) if bar_open < stop else stop
                exit_index = bar_index
                exit_reason = "STOP_LOSS"
                break
            if bar_high >= target_1 and not target_1_hit:
                target_1_hit = True
                target_1_date = frame.index[bar_index]
            if bar_high >= target_2:
                target_2_hit = True
                exit_price = target_2
                exit_index = bar_index
                exit_reason = "TARGET_2"
                break

        gross_return = (exit_price / entry - 1.0) * 100.0
        net_return = gross_return - (round_trip_cost_bps / 100.0)
        trades.append({
            "symbol": symbol,
            "signal_date": frame.index[signal_index],
            "entry_date": entry_date,
            "exit_date": frame.index[exit_index],
            "entry_price": round(entry, 2),
            "stop_loss": round(stop, 2),
            "target_1": round(target_1, 2),
            "target_2": round(target_2, 2),
            "exit_price": round(exit_price, 2),
            "exit_reason": exit_reason,
            "target_1_hit": target_1_hit,
            "target_1_date": target_1_date,
            "target_2_hit": target_2_hit,
            "gross_return_pct": round(gross_return, 3),
            "net_return_pct": round(net_return, 3),
            "holding_sessions": exit_index - entry_index + 1,
            "score": int(scan["score"]),
            "score_coverage": scan["score_coverage"],
        })
        next_available_index = exit_index + 1

    trade_frame = pd.DataFrame(trades)
    returns = trade_frame["net_return_pct"].astype(float).tolist() if not trade_frame.empty else []
    winners = [value for value in returns if value > 0]
    losers = [value for value in returns if value < 0]
    gross_profit = sum(winners)
    gross_loss = abs(sum(losers))
    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        equity *= 1 + value / 100.0
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1.0)
    summary = {
        "trades": len(returns),
        "win_rate_pct": round(len(winners) / len(returns) * 100, 2) if returns else None,
        "expectancy_per_trade_pct": round(sum(returns) / len(returns), 3) if returns else None,
        "average_return_pct": round(sum(returns) / len(returns), 3) if returns else None,
        "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss else None,
        "compounded_return_pct": round((equity - 1) * 100, 3) if returns else None,
        "trade_sequence_drawdown_pct": round(max_drawdown * 100, 3) if returns else None,
        "target_1_hit_rate_pct": round(float(trade_frame["target_1_hit"].mean()) * 100, 2) if returns else None,
        "target_2_hit_rate_pct": round(float(trade_frame["target_2_hit"].mean()) * 100, 2) if returns else None,
        "stop_loss_rate_pct": round(float((trade_frame["exit_reason"] == "STOP_LOSS").mean()) * 100, 2) if returns else None,
        "time_exit_rate_pct": round(float((trade_frame["exit_reason"] == "TIME_EXIT").mean()) * 100, 2) if returns else None,
    }
    return {
        "symbol": symbol,
        "date_start": str(frame.index[0].date()),
        "date_end": str(frame.index[-1].date()),
        "holding_sessions": holding_sessions,
        "round_trip_cost_bps": float(round_trip_cost_bps),
        "summary": summary,
        "trades": trade_frame,
        "eligible_trade_count": len(trade_frame),
        "rejection_counts": pd.DataFrame(
            [{"setup_status": key, "count": value} for key, value in sorted(rejection_counts.items())]
        ),
        "skipped_overlapping_signals": skipped_overlap,
        "methodology": (
            "Current daily scanner and swing eligibility rules are evaluated at each completed close. "
            "Eligible signals enter at the next session open. Stop and Target 2 are checked against "
            "daily OHLC; if both are touched in one candle, stop is assumed first. Target 1 is an "
            "interim hit-rate milestone; Target 2 is the profit exit. If neither stop nor Target 2 "
            "is reached, exit at the close after the configured holding sessions. Net return subtracts "
            "the configured round-trip cost estimate. Trades are non-overlapping per symbol."
        ),
    }
