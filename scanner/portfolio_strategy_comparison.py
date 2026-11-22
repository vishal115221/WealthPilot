"""Fair portfolio-level comparison for strategy experiments.

Consumes completed portfolio simulations; it does not execute trades. Candidate
and baseline must use identical simulation assumptions and daily valuation dates.
"""
from config.capabilities import require_capability
from __future__ import annotations

import math
import pandas as pd

_REQUIRED_CONFIG = (
    "universe", "symbols", "timeframe", "start_date", "end_date",
    "initial_capital", "execution_model", "round_trip_cost_bps",
    "holding_sessions", "risk_per_trade_pct", "max_positions",
)


def _normalise_config(config: dict, label: str) -> dict:
    if not isinstance(config, dict):
        raise ValueError(f"{label}_config must be a dictionary.")
    missing = [key for key in _REQUIRED_CONFIG if key not in config]
    if missing:
        raise ValueError(f"{label}_config is missing required assumptions: {', '.join(missing)}.")
    if not isinstance(config["symbols"], (list, tuple)) or not config["symbols"]:
        raise ValueError(f"{label}_config symbols must be a non-empty list.")
    normalised = dict(config)
    normalised["symbols"] = tuple(sorted(str(item).strip().upper() for item in config["symbols"]))
    if not math.isfinite(float(config["initial_capital"])) or float(config["initial_capital"]) <= 0:
        raise ValueError(f"{label}_config initial_capital must be positive.")
    if not math.isfinite(float(config["round_trip_cost_bps"])) or not 0 <= float(config["round_trip_cost_bps"]) <= 500:
        raise ValueError(f"{label}_config round_trip_cost_bps must be between 0 and 500.")
    if not math.isfinite(float(config["risk_per_trade_pct"])) or not 0 < float(config["risk_per_trade_pct"]) <= 2:
        raise ValueError(f"{label}_config risk_per_trade_pct must be greater than 0 and at most 2.")
    if not isinstance(config["max_positions"], int) or config["max_positions"] < 1:
        raise ValueError(f"{label}_config max_positions must be a positive integer.")
    if not isinstance(config["holding_sessions"], int) or config["holding_sessions"] < 1:
        raise ValueError(f"{label}_config holding_sessions must be a positive integer.")
    return normalised


def _curve_metrics(curve: pd.DataFrame, initial_capital: float) -> dict:
    equity = pd.to_numeric(curve["equity"], errors="coerce")
    if equity.isna().any() or (equity <= 0).any():
        raise ValueError("Portfolio equity curves must contain finite positive equity values.")
    peaks = equity.cummax()
    drawdown = (equity / peaks - 1.0) * 100.0
    start = pd.Timestamp(curve["date"].iloc[0])
    end = pd.Timestamp(curve["date"].iloc[-1])
    elapsed_days = max(1, (end - start).days)
    final_equity = float(equity.iloc[-1])
    return {
        "initial_equity": round(float(initial_capital), 2),
        "final_equity": round(final_equity, 2),
        "total_return_pct": round((final_equity / initial_capital - 1) * 100, 3),
        "cagr_pct": round(((final_equity / initial_capital) ** (365.25 / elapsed_days) - 1) * 100, 3),
        "max_drawdown_pct": round(float(drawdown.min()), 3),
    }


def evaluate_portfolio_strategy_comparison(
    candidate_result: dict,
    baseline_result: dict,
    *,
    candidate_config: dict,
    baseline_config: dict,
    benchmark: pd.DataFrame,
) -> dict:
    """Compare daily portfolio equity curves under exactly matched assumptions."""
    require_capability("research.backtesting")
    candidate_cfg = _normalise_config(candidate_config, "candidate")
    baseline_cfg = _normalise_config(baseline_config, "baseline")
    if candidate_cfg != baseline_cfg:
        differing = sorted(key for key in candidate_cfg if candidate_cfg[key] != baseline_cfg[key])
        raise ValueError(f"Candidate and baseline assumptions must match; differences: {', '.join(differing)}.")

    def curve_from(result: dict, label: str) -> pd.DataFrame:
        if not isinstance(result, dict) or not isinstance(result.get("equity_curve"), pd.DataFrame):
            raise ValueError(f"{label}_result must contain an equity_curve DataFrame.")
        curve = result["equity_curve"].copy()
        if not {"date", "equity"}.issubset(curve.columns) or curve.empty:
            raise ValueError(f"{label} equity_curve must contain date and equity columns.")
        curve["date"] = pd.to_datetime(curve["date"], errors="coerce")
        curve["equity"] = pd.to_numeric(curve["equity"], errors="coerce")
        if curve["date"].isna().any() or curve["date"].duplicated().any():
            raise ValueError(f"{label} equity_curve dates must be valid and unique.")
        curve = curve.sort_values("date").reset_index(drop=True)
        return curve

    candidate = curve_from(candidate_result, "candidate")
    baseline = curve_from(baseline_result, "baseline")
    if not candidate["date"].equals(baseline["date"]):
        raise ValueError("Candidate and baseline equity curves must use identical valuation dates.")
    initial_capital = float(candidate_cfg["initial_capital"])
    if float(baseline_cfg["initial_capital"]) != initial_capital:
        raise ValueError("Candidate and baseline initial capital must match.")

    if not isinstance(benchmark, pd.DataFrame) or benchmark.empty or "Close" not in benchmark:
        raise ValueError("benchmark must be a non-empty DataFrame with a Close column.")
    bench = benchmark.copy()
    bench.index = pd.to_datetime(bench.index, errors="coerce")
    if bench.index.isna().any() or bench.index.has_duplicates:
        raise ValueError("benchmark dates must be valid and unique.")
    close = pd.to_numeric(bench["Close"], errors="coerce").dropna().sort_index()
    dates = pd.DatetimeIndex(candidate["date"])
    if close.empty or close.index.min() > dates[0] or close.index.max() < dates[-1]:
        raise ValueError("benchmark must cover the full portfolio valuation period.")
    aligned_benchmark = close.reindex(dates, method="ffill")
    if aligned_benchmark.isna().any() or float(aligned_benchmark.iloc[0]) <= 0:
        raise ValueError("benchmark cannot be aligned to the portfolio valuation dates.")
    benchmark_equity = initial_capital * aligned_benchmark / float(aligned_benchmark.iloc[0])
    benchmark_curve = pd.DataFrame({"date": dates, "equity": benchmark_equity.to_numpy()})

    candidate_metrics = _curve_metrics(candidate, initial_capital)
    baseline_metrics = _curve_metrics(baseline, initial_capital)
    benchmark_metrics = _curve_metrics(benchmark_curve, initial_capital)
    return {
        "assumptions": candidate_cfg,
        "candidate": candidate_metrics,
        "baseline": baseline_metrics,
        "benchmark": benchmark_metrics,
        "candidate_vs_baseline_return_pct_points": round(
            candidate_metrics["total_return_pct"] - baseline_metrics["total_return_pct"], 3
        ),
        "candidate_vs_benchmark_return_pct_points": round(
            candidate_metrics["total_return_pct"] - benchmark_metrics["total_return_pct"], 3
        ),
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
        "interpretation_warning": (
            "Comparison uses daily portfolio equity curves with shared-capital simulations and matched "
            "assumptions. Benchmark is a buy-and-hold price-return proxy normalised to the same initial "
            "capital; dividends, taxes and benchmark investability costs are not included. Results are "
            "historical research evidence, not a guarantee of future performance or permission to trade."
        ),
    }
