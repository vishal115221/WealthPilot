"""Rolling walk-forward validation for scanner score thresholds.

Thresholds are selected only from completed training-window trades, then frozen
for the immediately following unseen test window. This is a research study,
not a live signal or portfolio simulator.
"""
from __future__ import annotations

import math
import pandas as pd

from scanner.evaluation import (
    _summary,
    _validate_prices,
    evaluate_scanner_history,
)


def _non_overlapping(events: pd.DataFrame, threshold: int) -> pd.DataFrame:
    selected = events[
        (events["score"] >= threshold)
        & (events["score_coverage"] == "100%")
    ].sort_values(["entry_date", "exit_date"])
    accepted = []
    last_exit = None
    for _, event in selected.iterrows():
        if last_exit is None or event["entry_date"] > last_exit:
            accepted.append(event)
            last_exit = event["exit_date"]
    return pd.DataFrame(accepted, columns=events.columns)


def _returns(events: pd.DataFrame) -> list[float]:
    if events.empty:
        return []
    return [float(value) for value in events["net_return_pct"].tolist()]


def walk_forward_validate(
    prices: pd.DataFrame,
    *,
    symbol: str = "SYMBOL",
    horizon: int = 5,
    round_trip_cost_bps: float = 20.0,
    train_sessions: int = 252,
    test_sessions: int = 63,
    step_sessions: int | None = None,
    thresholds: tuple[int, ...] = (60, 65, 70, 75, 80, 85),
    minimum_training_trades: int = 5,
) -> dict:
    """Select score threshold in rolling training windows and test out of sample."""
    frame = _validate_prices(prices, "prices")
    if not isinstance(horizon, int) or horizon <= 0:
        raise ValueError("horizon must be a positive integer.")
    if train_sessions <= 0 or test_sessions <= 0:
        raise ValueError("train_sessions and test_sessions must be positive.")
    step = test_sessions if step_sessions is None else step_sessions
    if step <= 0:
        raise ValueError("step_sessions must be positive.")
    if minimum_training_trades <= 0:
        raise ValueError("minimum_training_trades must be positive.")
    if not thresholds or any(
        not isinstance(value, int) or not 0 <= value <= 100
        for value in thresholds
    ):
        raise ValueError("thresholds must be non-empty integers from 0 to 100.")
    if len(set(thresholds)) != len(thresholds):
        raise ValueError("thresholds must be unique.")
    if not math.isfinite(round_trip_cost_bps) or round_trip_cost_bps < 0:
        raise ValueError("round_trip_cost_bps must be finite and non-negative.")
    if len(frame) < 50 + train_sessions + test_sessions + horizon + 1:
        raise ValueError(
            "Insufficient history for the requested training, test and horizon windows."
        )

    # Signals are computed causally from each historical prefix. Events are
    # subsequently assigned to windows only when their complete holding period
    # fits inside that window, preventing boundary leakage.
    study = evaluate_scanner_history(
        frame,
        symbol=symbol,
        horizons=(horizon,),
        round_trip_cost_bps=round_trip_cost_bps,
        minimum_score=min(thresholds),
    )
    events = study["events"].copy()
    date_to_position = {date: index for index, date in enumerate(frame.index)}
    events["signal_position"] = events["signal_date"].map(date_to_position)
    events["entry_position"] = events["entry_date"].map(date_to_position)
    events["exit_position"] = events["exit_date"].map(date_to_position)
    events = events.dropna(subset=["signal_position", "entry_position", "exit_position"])
    events[["signal_position", "entry_position", "exit_position"]] = events[
        ["signal_position", "entry_position", "exit_position"]
    ].astype(int)

    folds = []
    all_test_returns = []
    train_start = 0
    train_end = train_sessions - 1
    test_start = train_end + 1
    fold_number = 1

    while test_start + test_sessions - 1 < len(frame) - horizon:
        test_end = test_start + test_sessions - 1
        training_events = events[
            (events["signal_position"] >= train_start)
            & (events["exit_position"] <= train_end)
        ]
        test_events = events[
            (events["signal_position"] >= test_start)
            & (events["exit_position"] <= test_end)
        ]

        candidates = []
        for threshold in thresholds:
            train_trades = _non_overlapping(training_events, threshold)
            train_returns = _returns(train_trades)
            if len(train_returns) < minimum_training_trades:
                continue
            summary = _summary(train_returns)
            candidates.append((
                summary["expectancy_per_trade_pct"],
                summary["profit_factor"] if summary["profit_factor"] is not None else float("inf"),
                threshold,
                len(train_returns),
            ))

        if candidates:
            # Optimize training expectancy; use profit factor then the lower
            # threshold only as deterministic tie-breakers.
            selected = max(candidates, key=lambda item: (item[0], item[1], -item[2]))
            chosen_threshold = selected[2]
            training_trade_count = selected[3]
            test_trades = _non_overlapping(test_events, chosen_threshold)
            test_returns = _returns(test_trades)
            all_test_returns.extend(test_returns)
            test_summary = _summary(test_returns, include_sequence_drawdown=True)
            status = "TESTED"
        else:
            chosen_threshold = None
            training_trade_count = 0
            test_summary = _summary([], include_sequence_drawdown=True)
            status = "INSUFFICIENT_TRAINING_TRADES"

        folds.append({
            "fold": fold_number,
            "train_start": str(frame.index[train_start].date()),
            "train_end": str(frame.index[train_end].date()),
            "test_start": str(frame.index[test_start].date()),
            "test_end": str(frame.index[test_end].date()),
            "selected_threshold": chosen_threshold,
            "training_trades": training_trade_count,
            "test_status": status,
            **{f"test_{key}": value for key, value in test_summary.items()},
        })
        fold_number += 1
        train_start += step
        train_end += step
        test_start += step

    if not folds:
        raise ValueError("No complete walk-forward folds could be constructed.")

    tested_returns = [
        value for fold in folds if fold["test_status"] == "TESTED"
        for value in _returns(
            _non_overlapping(
                events[
                    (events["signal_position"] >= date_to_position[pd.Timestamp(fold["test_start"])])
                    & (events["exit_position"] <= date_to_position[pd.Timestamp(fold["test_end"])])
                ],
                fold["selected_threshold"],
            )
        )
    ]
    return {
        "symbol": symbol,
        "horizon_sessions": horizon,
        "round_trip_cost_bps": round_trip_cost_bps,
        "train_sessions": train_sessions,
        "test_sessions": test_sessions,
        "step_sessions": step,
        "fold_count": len(folds),
        "tested_fold_count": sum(fold["test_status"] == "TESTED" for fold in folds),
        "out_of_sample_summary": _summary(tested_returns, include_sequence_drawdown=True),
        "folds": pd.DataFrame(folds),
        "methodology": (
            "Each fold selects a score threshold using only non-overlapping training "
            "trades whose full exit occurs by the training-window end. The selected "
            "threshold is frozen for the next unseen test window. Test trades must "
            "close within that test window. Signals use causal historical prefixes; "
            "costs are an illustrative round-trip basis-point estimate. No capital "
            "sizing, slippage model, taxes, liquidity or order execution is simulated."
        ),
    }
