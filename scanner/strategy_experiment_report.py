"""Proposal-to-evidence report assembly for the WealthPilot Strategy Lab.

The caller supplies trade ledgers produced by reviewed deterministic
backtest implementations plus run metadata. Candidate and baseline metadata
must match before their results can be compared.
"""
from __future__ import annotations

import pandas as pd

from scanner.strategy_lab import evaluate_strategy_experiment
from scanner.strategy_proposals import StrategyProposal
from scanner.portfolio_strategy_comparison import evaluate_portfolio_strategy_comparison
from scanner.strategy_evidence_report import render_strategy_evidence_report


COMPARISON_FIELDS = (
    "universe",
    "symbols",
    "timeframe",
    "start_date",
    "end_date",
    "execution_model",
    "round_trip_cost_bps",
    "holding_sessions",
)


def run_strategy_proposal_experiment(
    proposal: StrategyProposal,
    candidate_trades: pd.DataFrame,
    baseline_trades: pd.DataFrame,
    benchmark_prices: pd.DataFrame,
    *,
    candidate_config: dict,
    baseline_config: dict,
    train_end,
    validation_end,
    minimum_trades_per_oos_period: int = 30,
    maximum_drawdown_pct: float = 20.0,
    candidate_portfolio_result: dict | None = None,
    baseline_portfolio_result: dict | None = None,
    candidate_portfolio_config: dict | None = None,
    baseline_portfolio_config: dict | None = None,
) -> dict:
    """Create an evidence report only when candidate and baseline are comparable.

    Both configurations must explicitly describe the same universe, symbols,
    timeframe, data interval, execution model, transaction costs and holding
    period. Candidate strategy logic/parameters may differ; evaluation
    assumptions may not.
    """
    if not isinstance(proposal, StrategyProposal):
        raise TypeError("proposal must be a StrategyProposal.")
    proposal_record = proposal.to_record()
    comparison = _validate_comparable_configs(candidate_config, baseline_config, proposal_record)
    benchmark = _validate_benchmark(benchmark_prices)

    start = pd.Timestamp(comparison["start_date"])
    end = pd.Timestamp(comparison["end_date"])
    if end <= start:
        raise ValueError("end_date must be later than start_date.")
    if benchmark.index.min() > start or benchmark.index.max() < end:
        raise ValueError("NIFTY benchmark must cover the full configured experiment date range.")

    evaluation = evaluate_strategy_experiment(
        candidate_trades,
        baseline_trades,
        train_end=train_end,
        validation_end=validation_end,
        minimum_trades_per_oos_period=minimum_trades_per_oos_period,
        maximum_drawdown_pct=maximum_drawdown_pct,
    )

    portfolio_inputs = (
        candidate_portfolio_result, baseline_portfolio_result,
        candidate_portfolio_config, baseline_portfolio_config,
    )
    if any(item is not None for item in portfolio_inputs) and not all(
        item is not None for item in portfolio_inputs
    ):
        raise ValueError(
            "Provide both portfolio results and both portfolio configs together."
        )
    portfolio_comparison = None
    if all(item is not None for item in portfolio_inputs):
        portfolio_comparison = evaluate_portfolio_strategy_comparison(
            candidate_portfolio_result,
            baseline_portfolio_result,
            candidate_config=candidate_portfolio_config,
            baseline_config=baseline_portfolio_config,
            benchmark=benchmark,
        )

    benchmark_periods = _benchmark_period_returns(
        benchmark,
        pd.Timestamp(train_end),
        pd.Timestamp(validation_end),
    )
    result = {
        "proposal": proposal_record,
        "comparison_contract": comparison,
        "experiment": evaluation,
        "portfolio_level_comparison": portfolio_comparison,
        "nifty_benchmark": benchmark_periods,
        "evidence_comparison": {
            "validation": _compare_period(
                evaluation["periods"]["validation"], benchmark_periods["validation"]
            ),
            "test": _compare_period(
                evaluation["periods"]["test"], benchmark_periods["test"]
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
    result["human_readable_report"] = render_strategy_evidence_report(result)
    return result


def _validate_comparable_configs(candidate: dict, baseline: dict, proposal: dict) -> dict:
    if not isinstance(candidate, dict) or not isinstance(baseline, dict):
        raise TypeError("candidate_config and baseline_config must be dictionaries.")
    missing = [
        f"{name}.{field}"
        for name, config in (("candidate_config", candidate), ("baseline_config", baseline))
        for field in COMPARISON_FIELDS
        if field not in config
    ]
    if missing:
        raise ValueError(f"Backtest configuration missing required fields: {missing}")
    normalized = {}
    for field in COMPARISON_FIELDS:
        left, right = candidate[field], baseline[field]
        if field == "symbols":
            if not isinstance(left, (list, tuple, set)) or not isinstance(right, (list, tuple, set)):
                raise ValueError("symbols must be a list, tuple or set.")
            left, right = sorted({str(item).strip().upper() for item in left}), sorted(
                {str(item).strip().upper() for item in right}
            )
            if not left or not right:
                raise ValueError("symbols cannot be empty.")
        elif field in {"start_date", "end_date"}:
            left, right = str(pd.Timestamp(left).date()), str(pd.Timestamp(right).date())
        elif field == "round_trip_cost_bps":
            left, right = float(left), float(right)
        else:
            left, right = str(left), str(right)
        if left != right:
            raise ValueError(f"Candidate and baseline backtest configurations differ for {field}.")
        normalized[field] = left
    if normalized["universe"] != proposal["universe"]:
        raise ValueError("Backtest universe does not match the proposal universe.")
    if normalized["timeframe"] != proposal["timeframe"]:
        raise ValueError("Backtest timeframe does not match the proposal timeframe.")
    if not 0 <= normalized["round_trip_cost_bps"] <= 500:
        raise ValueError("round_trip_cost_bps must be between 0 and 500.")
    if int(normalized["holding_sessions"]) <= 0:
        raise ValueError("holding_sessions must be positive.")
    return normalized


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
                "return_pct": None, "start_date": None, "end_date": None,
                "observations": int(len(period)),
            }
            continue
        first, last = float(period["Close"].iloc[0]), float(period["Close"].iloc[-1])
        result[name] = {
            "return_pct": round((last / first - 1.0) * 100.0, 4),
            "start_date": period.index[0], "end_date": period.index[-1],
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
            if strategy_return is not None and benchmark_return is not None else None
        ),
        "warning": (
            "Candidate return compounds trade returns, not daily portfolio equity. "
            "This is indicative only and is not a like-for-like portfolio comparison."
        ),
    }
