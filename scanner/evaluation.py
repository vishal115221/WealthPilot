"""Historical evaluation for the multi-factor scanner.

Signals are calculated using data available at each candle close. Entries
occur at the next session open; exits are measured at the horizon close.
This is an event study plus a separate non-overlapping threshold simulation.
"""
from __future__ import annotations

import math
import pandas as pd

from scanner.scanner import score_latest_candle
from config.capabilities import require_capability


DEFAULT_HORIZONS = (5, 10, 20)
DEFAULT_SCORE_BINS = (
    ("0-39", 0, 39),
    ("40-59", 40, 59),
    ("60-69", 60, 69),
    ("70-79", 70, 79),
    ("80-100", 80, 100),
)


def _validate_prices(prices: pd.DataFrame, name: str) -> pd.DataFrame:
    if not isinstance(prices, pd.DataFrame):
        raise TypeError(f"{name} must be a pandas DataFrame.")
    if prices.empty:
        raise ValueError(f"{name} cannot be empty.")
    missing = {"Open", "High", "Low", "Close"}.difference(prices.columns)
    if missing:
        raise ValueError(f"{name} is missing columns: {sorted(missing)}")
    frame = prices.copy().sort_index()
    if frame.index.has_duplicates:
        raise ValueError(f"{name} contains duplicate candle dates.")
    for column in ("Open", "High", "Low", "Close"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
    if (frame[["Open", "High", "Low", "Close"]] <= 0).any().any():
        raise ValueError(f"{name} contains non-positive OHLC prices.")
    return frame


def _max_drawdown(returns: list[float]) -> float:
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for value in returns:
        equity *= 1.0 + value / 100.0
        peak = max(peak, equity)
        if peak > 0:
            worst = min(worst, (equity / peak) - 1.0)
    return worst * 100.0


def _summary(returns: list[float], *, include_sequence_drawdown: bool = False) -> dict:
    if not returns:
        result = {
            "trades": 0,
            "win_rate_pct": None,
            "average_return_pct": None,
            "median_return_pct": None,
            "average_win_pct": None,
            "average_loss_pct": None,
            "expectancy_per_trade_pct": None,
            "gross_profit_pct_sum": 0.0,
            "gross_loss_pct_sum": 0.0,
            "profit_factor": None,
            "compounded_return_pct": None,
        }
        if include_sequence_drawdown:
            result["trade_sequence_drawdown_pct"] = None
        return result
    winners = [value for value in returns if value > 0]
    losers = [value for value in returns if value < 0]
    gross_profit = sum(winners)
    gross_loss = abs(sum(losers))
    compounded_equity = 1.0
    for value in returns:
        compounded_equity *= 1.0 + value / 100.0
    result = {
        "trades": len(returns),
        "win_rate_pct": round(len(winners) / len(returns) * 100, 2),
        "average_return_pct": round(sum(returns) / len(returns), 3),
        "expectancy_per_trade_pct": round(sum(returns) / len(returns), 3),
        "median_return_pct": round(float(pd.Series(returns).median()), 3),
        "average_win_pct": (
            round(gross_profit / len(winners), 3) if winners else 0.0
        ),
        "average_loss_pct": (
            round(sum(losers) / len(losers), 3) if losers else 0.0
        ),
        "gross_profit_pct_sum": round(gross_profit, 3),
        "gross_loss_pct_sum": round(gross_loss, 3),
        "profit_factor": (
            round(gross_profit / gross_loss, 3) if gross_loss > 0 else None
        ),
        "compounded_return_pct": round((compounded_equity - 1.0) * 100.0, 3),
    }
    if include_sequence_drawdown:
        result["trade_sequence_drawdown_pct"] = round(
            _max_drawdown(returns), 3
        )
    return result


def evaluate_scanner_history(
    prices: pd.DataFrame,
    benchmark: pd.DataFrame | None = None,
    *,
    symbol: str = "SYMBOL",
    benchmark_symbol: str = "BENCHMARK",
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    round_trip_cost_bps: float = 20.0,
    minimum_score: int = 70,
) -> dict:
    """Evaluate historical scores without using future candles in a signal.

    Score-band statistics are event-study results and can contain overlapping
    trades. The threshold simulation is non-overlapping per instrument.
    Round-trip costs are a configurable estimate in basis points, not an
    exchange/broker-specific tax calculation.
    """
    require_capability("research.backtesting")
    require_capability("strategy.swing")
    frame = _validate_prices(prices, "prices")
    if benchmark is not None:
        benchmark_frame = _validate_prices(benchmark, "benchmark")
    else:
        benchmark_frame = None

    if not horizons or any(
        not isinstance(value, int) or value <= 0 for value in horizons
    ):
        raise ValueError("horizons must contain positive integers.")
    if round_trip_cost_bps < 0 or not math.isfinite(round_trip_cost_bps):
        raise ValueError("round_trip_cost_bps must be finite and non-negative.")
    if not 0 <= minimum_score <= 100:
        raise ValueError("minimum_score must be between 0 and 100.")

    max_horizon = max(horizons)
    if len(frame) < 50 + max_horizon + 1:
        raise ValueError(
            f"At least {50 + max_horizon + 1} valid candles are required."
        )

    benchmark_lookup = {}
    if benchmark_frame is not None:
        benchmark_lookup = {
            date: row for date, row in benchmark_frame.iterrows()
        }

    cost_pct = round_trip_cost_bps / 100.0
    events = []
    for signal_index in range(49, len(frame) - max_horizon - 1):
        history = frame.iloc[: signal_index + 1]
        try:
            scored = score_latest_candle(history, symbol)
        except (ValueError, TypeError, IndexError):
            continue

        entry_index = signal_index + 1
        entry_date = frame.index[entry_index]
        entry_price = float(frame["Open"].iloc[entry_index])
        if entry_price <= 0:
            continue

        benchmark_entry = None
        if benchmark_lookup:
            benchmark_row = benchmark_lookup.get(entry_date)
            if benchmark_row is not None:
                benchmark_entry = float(benchmark_row["Open"])

        for horizon in horizons:
            # Entry is the next session's open; hold for the requested
            # number of complete sessions, then exit at that session's close.
            exit_index = entry_index + horizon
            exit_date = frame.index[exit_index]
            exit_price = float(frame["Close"].iloc[exit_index])
            gross = (exit_price / entry_price - 1.0) * 100.0
            net = gross - cost_pct

            benchmark_return = None
            if benchmark_entry is not None:
                benchmark_exit_row = benchmark_lookup.get(exit_date)
                if benchmark_exit_row is not None and benchmark_entry > 0:
                    benchmark_return = (
                        float(benchmark_exit_row["Close"]) / benchmark_entry - 1
                    ) * 100.0 - cost_pct

            events.append({
                "symbol": symbol,
                "signal_date": frame.index[signal_index],
                "entry_date": entry_date,
                "exit_date": exit_date,
                "horizon": horizon,
                "score": int(scored["score"]),
                "score_coverage": scored["score_coverage"],
                "signal": scored["signal"],
                "entry_price": entry_price,
                "exit_price": exit_price,
                "gross_return_pct": gross,
                "net_return_pct": net,
                "benchmark_return_pct": benchmark_return,
            })

    if not events:
        raise ValueError("No valid historical scanner signals were generated.")

    event_frame = pd.DataFrame(events)
    band_rows = []
    for horizon in horizons:
        horizon_events = event_frame[event_frame["horizon"] == horizon]
        for label, lower, upper in DEFAULT_SCORE_BINS:
            selected = horizon_events[
                horizon_events["score"].between(lower, upper)
            ]
            # These event observations overlap, so no portfolio drawdown
            # is meaningful for a score band.
            summary = _summary(selected["net_return_pct"].tolist())
            benchmark_values = selected["benchmark_return_pct"].dropna()
            band_rows.append({
                "horizon_days": horizon,
                "score_band": label,
                **summary,
                "average_benchmark_return_pct": (
                    round(float(benchmark_values.mean()), 3)
                    if not benchmark_values.empty else None
                ),
            })

    simulation_rows = []
    for horizon in horizons:
        selected = event_frame[
            (event_frame["horizon"] == horizon)
            & (event_frame["score"] >= minimum_score)
            & (event_frame["score_coverage"] == "100%")
        ].sort_values("entry_date")

        accepted = []
        last_exit = None
        for _, event in selected.iterrows():
            if last_exit is None or event["entry_date"] > last_exit:
                accepted.append(event)
                last_exit = event["exit_date"]

        returns = [float(item["net_return_pct"]) for item in accepted]
        bench_returns = [
            float(item["benchmark_return_pct"])
            for item in accepted
            if pd.notna(item["benchmark_return_pct"])
        ]
        simulation_rows.append({
            "horizon_days": horizon,
            "minimum_score": minimum_score,
            **_summary(returns, include_sequence_drawdown=True),
            "average_benchmark_return_pct": (
                round(sum(bench_returns) / len(bench_returns), 3)
                if bench_returns else None
            ),
        })

    return {
        "symbol": symbol,
        "benchmark_symbol": benchmark_symbol if benchmark_frame is not None else None,
        "round_trip_cost_bps": round_trip_cost_bps,
        "minimum_score": minimum_score,
        "event_count": len(event_frame),
        "date_start": str(frame.index[0].date()),
        "date_end": str(frame.index[-1].date()),
        "score_bands": pd.DataFrame(band_rows),
        "threshold_simulation": pd.DataFrame(simulation_rows),
        "events": event_frame,
        "methodology": (
            "Signal at candle close; entry at next session open; exit at the "
            "close after the full requested number of holding sessions. "
            "Event-study score bands may overlap and therefore omit drawdown. "
            "Threshold "
            "simulation accepts only non-overlapping trades per symbol. Its "
            "trade-sequence drawdown assumes sequential full-capital compounding "
            "and is not a position-sized portfolio drawdown. Net return "
            "subtracts the configured round-trip cost estimate."
        ),
    }
