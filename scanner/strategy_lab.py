"""Research-only strategy experiment scoring and promotion gates.

AI-generated hypotheses must be converted to reviewed, deterministic strategy
implementations before backtesting. This module evaluates their completed
trade ledgers; it never executes generated code or places orders.
"""
from __future__ import annotations
from config.capabilities import require_capability

import math
import pandas as pd


REQUIRED_TRADE_COLUMNS = {"entry_date", "exit_date", "net_return_pct"}


def evaluate_strategy_experiment(
    candidate_trades: pd.DataFrame,
    baseline_trades: pd.DataFrame,
    *,
    train_end,
    validation_end,
    minimum_trades_per_oos_period: int = 30,
    maximum_drawdown_pct: float = 20.0,
) -> dict:
    """Compare candidate with baseline across chronological train/validation/test.

    A trade is included in a period only when both its entry and exit dates
    fall inside that period. Boundary-crossing trades are excluded to avoid
    assigning outcomes to a period whose information horizon overlaps another.
    Drawdown is calculated on the compounded sequence of trade returns, not a
    daily portfolio equity curve.
    """
    require_capability("research.backtesting")
    if not isinstance(minimum_trades_per_oos_period, int) or minimum_trades_per_oos_period < 1:
        raise ValueError("minimum_trades_per_oos_period must be a positive integer.")
    if not math.isfinite(float(maximum_drawdown_pct)) or maximum_drawdown_pct <= 0:
        raise ValueError("maximum_drawdown_pct must be positive.")

    train_end = pd.Timestamp(train_end)
    validation_end = pd.Timestamp(validation_end)
    if validation_end <= train_end:
        raise ValueError("validation_end must be later than train_end.")

    candidate = _validate_trades(candidate_trades, "candidate_trades")
    baseline = _validate_trades(baseline_trades, "baseline_trades")

    periods = {
        "train": (None, train_end),
        "validation": (train_end, validation_end),
        "test": (validation_end, None),
    }
    report = {}
    for name, (start, end) in periods.items():
        candidate_period = _select_period(candidate, start, end)
        baseline_period = _select_period(baseline, start, end)
        report[name] = {
            "candidate": _metrics(candidate_period),
            "baseline": _metrics(baseline_period),
        }

    validation = report["validation"]["candidate"]
    test = report["test"]["candidate"]
    validation_base = report["validation"]["baseline"]
    test_base = report["test"]["baseline"]

    sufficient_samples = (
        validation["trades"] >= minimum_trades_per_oos_period
        and test["trades"] >= minimum_trades_per_oos_period
    )
    positive_expectancy = (
        validation["expectancy_per_trade_pct"] is not None
        and test["expectancy_per_trade_pct"] is not None
        and validation["expectancy_per_trade_pct"] > 0
        and test["expectancy_per_trade_pct"] > 0
    )
    drawdown_acceptable = (
        validation["max_trade_sequence_drawdown_pct"] is not None
        and test["max_trade_sequence_drawdown_pct"] is not None
        and validation["max_trade_sequence_drawdown_pct"] >= -maximum_drawdown_pct
        and test["max_trade_sequence_drawdown_pct"] >= -maximum_drawdown_pct
    )
    outperforms_baseline = (
        validation_base["expectancy_per_trade_pct"] is not None
        and test_base["expectancy_per_trade_pct"] is not None
        and validation["expectancy_per_trade_pct"] > validation_base["expectancy_per_trade_pct"]
        and test["expectancy_per_trade_pct"] > test_base["expectancy_per_trade_pct"]
    )

    checks = {
        "sufficient_out_of_sample_trades": sufficient_samples,
        "positive_out_of_sample_expectancy": positive_expectancy,
        "drawdown_within_limit": drawdown_acceptable,
        "outperforms_baseline_expectancy": outperforms_baseline,
    }
    passed = all(checks.values())
    return {
        "status": "ELIGIBLE_FOR_PAPER_TRADING_REVIEW" if passed else "REJECTED_OR_MORE_EVIDENCE_REQUIRED",
        "promotion_checks": checks,
        "periods": report,
        "boundaries": {
            "train_end": train_end,
            "validation_end": validation_end,
            "validation_period": "entry and exit after train_end and on/before validation_end",
            "test_period": "entry and exit after validation_end",
        },
        "minimum_trades_per_oos_period": minimum_trades_per_oos_period,
        "maximum_drawdown_pct": float(maximum_drawdown_pct),
        "limitations": [
            "Trade-sequence drawdown is not portfolio mark-to-market drawdown.",
            "Results depend on the upstream backtest's execution, cost and fill assumptions.",
            "A passing result is only eligible for human paper-trading review, not live trading.",
            "Repeated strategy searches can overfit even when a final holdout is used; preserve experiment history.",
        ],
        "research_only": True,
        "live_trading_approved": False,
    }


def _validate_trades(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise TypeError(f"{name} must be a pandas DataFrame.")
    missing = REQUIRED_TRADE_COLUMNS.difference(frame.columns)
    if missing:
        raise ValueError(f"{name} missing columns: {sorted(missing)}")
    result = frame.copy()
    result["entry_date"] = pd.to_datetime(result["entry_date"], errors="coerce")
    result["exit_date"] = pd.to_datetime(result["exit_date"], errors="coerce")
    result["net_return_pct"] = pd.to_numeric(result["net_return_pct"], errors="coerce")
    if result[list(REQUIRED_TRADE_COLUMNS)].isna().any().any():
        raise ValueError(f"{name} contains invalid dates or returns.")
    if (result["exit_date"] < result["entry_date"]).any():
        raise ValueError(f"{name} contains an exit before entry.")
    if not result["net_return_pct"].map(math.isfinite).all():
        raise ValueError(f"{name} contains non-finite returns.")
    return result.sort_values(["entry_date", "exit_date"]).reset_index(drop=True)


def _select_period(frame: pd.DataFrame, start, end) -> pd.DataFrame:
    mask = pd.Series(True, index=frame.index)
    if start is not None:
        mask &= frame["entry_date"] > start
        mask &= frame["exit_date"] > start
    if end is not None:
        mask &= frame["entry_date"] <= end
        mask &= frame["exit_date"] <= end
    return frame.loc[mask].copy()


def _metrics(frame: pd.DataFrame) -> dict:
    returns = frame["net_return_pct"].astype(float).tolist()
    wins = [value for value in returns if value > 0]
    losses = [value for value in returns if value < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    equity = peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        equity *= 1.0 + value / 100.0
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1.0)
    return {
        "trades": len(returns),
        "win_rate_pct": round(len(wins) / len(returns) * 100, 2) if returns else None,
        "expectancy_per_trade_pct": round(sum(returns) / len(returns), 4) if returns else None,
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss > 0 else None,
        "compounded_trade_return_pct": round((equity - 1.0) * 100.0, 4) if returns else None,
        "max_trade_sequence_drawdown_pct": round(max_drawdown * 100.0, 4) if returns else None,
    }
