"""Proposal-to-evidence report assembly for the WealthPilot Strategy Lab.

The caller supplies trade ledgers produced by reviewed deterministic
backtest implementations. This module validates the proposal and assembles
candidate/baseline/NIFTY evidence; it does not generate or execute strategy code.
"""
from __future__ import annotations

import pandas as pd

from scanner.strategy_lab import evaluate_strategy_experiment
from scanner.strategy_proposals import StrategyProposal


def run_strategy_proposal_experiment(
    proposal: StrategyProposal,
    candidate_trades: pd.DataFrame,
    baseline_trades: pd.DataFrame,
    benchmark_prices: pd.DataFrame,
    *,
    train_end,
    validation_end,
    minimum_trades_per_oos_period: int = 30,
    maximum_drawdown_pct: float = 20.0,
) -> dict:
    """Create a versioned evidence report for a reviewed strategy implementation.

    Candidate and baseline trade ledgers must come from separate deterministic
    backtest runs using the same universe, dates, execution assumptions and
    transaction-cost model. NIFTY benchmark prices must contain daily Close.
    """
    if not isinstance(proposal, StrategyProposal):
        raise TypeError("proposal must be a StrategyProposal.")
    proposal_record = proposal.to_record()
    benchmark = _validate_benchmark(benchmark_prices)

    evaluation = evaluate_strategy_experiment(
        candidate_trades,
        baseline_trades,
        train_end=train_end,
        validation_end=validation_end,
        minimum_trades_per_oos_period=minimum_trades_per_oos_period,
        maximum_drawdown_pct=maximum_drawdown_pct,
    )

    benchmark_periods = _benchmark_period_returns(
        benchmark,
        pd.Timestamp(train_end),
        pd.Timestamp(validation_end),
    )
    report = {
        "proposal": proposal_record,
        "experiment": evaluation,
        "nifty_benchmark": benchmark_periods,
        "evidence_comparison": {
            "validation": _compare_period(
                evaluation["periods"]["validation"],
                benchmark_periods["validation"],
            ),
            "test": _compare_period(
                evaluation["periods"]["test"],
                benchmark_periods["test"],
            ),
        },
        "status": evaluation["status"],
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
        "required_next_step": (
            "Human review of methodology and evidence, followed by a separately "
            "approved paper-trading trial. This report does not promote or deploy the strategy."
        ),
    }
    return report


def _validate_benchmark(frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame) or "Close" not in frame.columns:
        raise ValueError("benchmark_prices must be a DataFrame containing Close.")
    result = frame[["Close"]].copy().sort_index()
    if result.empty or result.index.has_duplicates:
        raise ValueError("benchmark_prices must be non-empty with unique dates.")
    result["Close"] = pd.to_numeric(result["Close"], errors="coerce")
    result = result.dropna(subset=["Close"])
    if result.empty or (result["Close"] <= 0).any():
        raise ValueError("benchmark Close prices must be valid and positive.")
    return result


def _benchmark_period_returns(frame: pd.DataFrame, train_end, validation_end) -> dict:
    ranges = {
        "train": (None, train_end, True),
        "validation": (train_end, validation_end, False),
        "test": (validation_end, None, False),
    }
    result = {}
    for name, (start, end, include_start) in ranges.items():
        period = frame
        if start is not None:
            period = period.loc[period.index >= start] if include_start else period.loc[period.index > start]
        if end is not None:
            period = period.loc[period.index <= end]
        if len(period) < 2:
            result[name] = {
                "return_pct": None,
                "start_date": None,
                "end_date": None,
                "observations": int(len(period)),
            }
            continue
        first = float(period["Close"].iloc[0])
        last = float(period["Close"].iloc[-1])
        result[name] = {
            "return_pct": round((last / first - 1.0) * 100.0, 4),
            "start_date": period.index[0],
            "end_date": period.index[-1],
            "observations": int(len(period)),
        }
    return result


def _compare_period(trade_metrics: dict, benchmark_metrics: dict) -> dict:
    strategy_return = trade_metrics["candidate"]["compounded_trade_return_pct"]
    benchmark_return = benchmark_metrics["return_pct"]
    return {
        "candidate_compounded_trade_return_pct": strategy_return,
        "nifty_buy_and_hold_return_pct": benchmark_return,
        "difference_percentage_points": (
            round(strategy_return - benchmark_return, 4)
            if strategy_return is not None and benchmark_return is not None
            else None
        ),
        "warning": (
            "Candidate return compounds trade returns, not daily portfolio equity. "
            "This is indicative only and is not a like-for-like portfolio comparison."
        ),
    }
