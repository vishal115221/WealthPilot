"""Retrospective chronological window analysis for strategy robustness.

This is not a pristine out-of-sample test: the full historical period has
already been inspected. Each evaluation window uses earlier candles only
for indicator warm-up; only trades entered and exited inside the window count.
"""
from __future__ import annotations

import argparse
import json

import pandas as pd

from data.providers.zerodha_provider import ZerodhaMarketDataProvider
from scanner.historical_research_data import load_historical_research_dataset
from scanner.pullback_swing_backtest import evaluate_pullback_swing_history
from scanner.regime_challenger_backtest import (
    evaluate_bull_breakout_history,
    evaluate_sideways_mean_reversion_history,
)
from scanner.market_regime import classify_market_regime
from scanner.regime_strategy_analysis import analyse_strategy_performance_by_regime
from scanner.swing_backtest import evaluate_swing_strategy_history
from scanner.swing_portfolio_backtest import evaluate_swing_portfolio


def build_parser():
    parser = argparse.ArgumentParser(
        description="Retrospective chronological robustness check for swing strategies."
    )
    parser.add_argument("--symbols", required=True, help="Comma-separated NSE symbols.")
    parser.add_argument("--benchmark", default="NIFTY 50")
    parser.add_argument("--period", default="5y")
    parser.add_argument("--interval", default="1d")
    parser.add_argument("--capital", type=float, default=60000.0)
    parser.add_argument("--cost-bps", type=float, default=20.0)
    parser.add_argument("--holding-sessions", type=int, default=20)
    parser.add_argument("--risk-per-trade-pct", type=float, default=0.5)
    parser.add_argument("--max-positions", type=int, default=3)
    parser.add_argument("--minimum-candles", type=int, default=252)
    parser.add_argument("--warmup-sessions", type=int, default=120)
    return parser


def _json_summary(result):
    return result["summary"]


def _date_label(value):
    timestamp = pd.Timestamp(value)
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("Asia/Kolkata")
    else:
        timestamp = timestamp.tz_convert("Asia/Kolkata")
    return str(timestamp.date())


def _window_evaluator(base_evaluator, start, end):
    """Wrap an evaluator and retain only complete trades inside the window."""
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)

    def evaluate(prices, **kwargs):
        result = base_evaluator(prices, entry_start=start_ts, **kwargs)
        trades = result["trades"].copy()
        if not trades.empty:
            entry = pd.to_datetime(trades["entry_date"])
            exit_ = pd.to_datetime(trades["exit_date"])
            trades = trades.loc[(entry >= start_ts) & (exit_ <= end_ts)].copy()
        result["trades"] = trades.reset_index(drop=True)
        result["eligible_trade_count"] = len(trades)
        return result

    return evaluate


def _make_windows(dates):
    # Deterministic chronological 60/20/20 split over available exchange dates.
    count = len(dates)
    first = max(1, int(count * 0.60))
    second = max(first + 1, int(count * 0.80))
    if second >= count:
        raise ValueError("Not enough distinct dates to form three chronological windows.")
    return [
        ("TRAIN", dates[0], dates[first - 1]),
        ("VALIDATION", dates[first], dates[second - 1]),
        ("TEST", dates[second], dates[-1]),
    ]


def _evaluate_window(histories, benchmark, start, end, warmup_sessions, shared):
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    # Preserve preceding rows for indicator calculations, but exclude trades
    # that are not fully opened and closed inside the evaluation window.
    sliced = {}
    for symbol, frame in histories.items():
        dates = pd.DatetimeIndex(frame.index)
        prior = dates[dates < start_ts]
        warmup_start = prior[max(0, len(prior) - warmup_sessions)] if len(prior) else start_ts
        sliced[symbol] = frame.loc[(frame.index >= warmup_start) & (frame.index <= end_ts)].copy()
    bench = benchmark.loc[(benchmark.index <= end_ts)].copy()
    if not bench.empty:
        prior_bench = bench.index[bench.index < start_ts]
        bench_start = prior_bench[max(0, len(prior_bench) - warmup_sessions)] if len(prior_bench) else start_ts
        bench = bench.loc[bench.index >= bench_start]

    # Build a point-in-time regime map: each date is classified using only
    # benchmark candles available through that completed date.
    regime_map = {}
    for position, date in enumerate(bench.index):
        history_to_date = bench.iloc[: position + 1]
        if len(history_to_date) < 60:
            continue
        regime_map[pd.Timestamp(date).date().isoformat()] = classify_market_regime(
            history_to_date, minimum_history=60
        )["regime"]

    results = {}
    evaluators = (
        ("current_baseline", evaluate_swing_strategy_history, {}),
        ("pullback_challenger", evaluate_pullback_swing_history, {}),
        ("bull_breakout_challenger", evaluate_bull_breakout_history, {"market_regimes": regime_map}),
        ("sideways_mean_reversion_challenger", evaluate_sideways_mean_reversion_history, {"market_regimes": regime_map}),
    )
    for label, evaluator, extra_kwargs in evaluators:
        def configured(prices, _evaluator=evaluator, _extra=extra_kwargs, **kwargs):
            return _evaluator(prices, **_extra, **kwargs)
        wrapped = _window_evaluator(configured, start_ts, end_ts)
        result = evaluate_swing_portfolio(
            sliced,
            benchmark=bench,
            strategy_evaluator=wrapped,
            evaluation_start=start_ts,
            **shared,
        )
        portfolio_trades = result["trades"].copy()
        if not portfolio_trades.empty:
            # Use the realised return on allocated capital from the shared
            # portfolio engine, not the unweighted single-symbol trade return.
            portfolio_trades["net_return_pct"] = portfolio_trades["portfolio_return_pct"]
        else:
            portfolio_trades = pd.DataFrame(
                columns=["signal_date", "net_return_pct", "exit_reason", "holding_sessions"]
            )
        regime_result = analyse_strategy_performance_by_regime(
            market_history=bench,
            strategy_trades={label: portfolio_trades},
        )
        results[label] = {
            "summary": _json_summary(result),
            "eligible_trades": int(len(result["trades"])),
            "regime_performance": regime_result["summary"].to_dict(orient="records"),
            "regime_analysis_method": regime_result["classification_method"],
            "regime_analysis_warning": regime_result["interpretation"],
            "date_start": _date_label(start_ts),
            "date_end": _date_label(end_ts),
            "portfolio_engine_valuation_start": result["date_start"],
            "portfolio_engine_valuation_end": result["date_end"],
            "note": "Prior candles are included for indicator warm-up; only in-window completed trades are counted.",
        }
    return results


def main(argv=None):
    args = build_parser().parse_args(argv)
    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    if not symbols:
        raise SystemExit("--symbols must contain at least one symbol.")
    if args.warmup_sessions < 120:
        raise SystemExit("--warmup-sessions must be at least 120 to support regime volatility history.")

    dataset = load_historical_research_dataset(
        ZerodhaMarketDataProvider(),
        symbols,
        benchmark_symbol=args.benchmark,
        period=args.period,
        interval=args.interval,
        minimum_candles=args.minimum_candles,
    )
    common_dates = sorted(set().union(*(set(frame.index) for frame in dataset["histories"].values())))
    if len(common_dates) < 100:
        raise SystemExit("Insufficient historical dates for chronological analysis.")
    windows = _make_windows(common_dates)
    shared = {
        "initial_capital": args.capital,
        "round_trip_cost_bps": args.cost_bps,
        "holding_sessions": args.holding_sessions,
        "risk_per_trade_pct": args.risk_per_trade_pct,
        "max_positions": args.max_positions,
    }
    output_windows = {}
    for name, start, end in windows:
        output_windows[name] = _evaluate_window(
            dataset["histories"], dataset["benchmark"], start, end,
            args.warmup_sessions, shared,
        )

    output = {
        "experiment": "RETROSPECTIVE_CHRONOLOGICAL_ROBUSTNESS_ANALYSIS",
        "status": "EXPLORATORY_RETROSPECTIVE_NOT_UNTOUCHED_OOS",
        "provider": dataset["provider"],
        "fetched_at_utc": dataset["fetched_at_utc"],
        "symbols": dataset["loaded_symbols"],
        "benchmark": dataset["benchmark_symbol"],
        "assumptions": {
            "initial_capital": args.capital,
            "round_trip_cost_bps": args.cost_bps,
            "holding_sessions": args.holding_sessions,
            "risk_per_trade_pct": args.risk_per_trade_pct,
            "max_positions": args.max_positions,
            "warmup_sessions": args.warmup_sessions,
            "regime_map_method": "point-in-time benchmark classification using completed candles through each signal date",
            "execution_model": "completed_daily_close_signal_next_session_open",
            "window_method": "chronological 60_percent_train_20_percent_validation_20_percent_test",
        },
        "data_manifest": dataset["manifest"],
        "windows": output_windows,
        "interpretation_warning": (
            "The historical dataset and full-period outcomes have already been inspected. "
            "These windows are useful for retrospective stability diagnostics only; they are "
            "not an untouched holdout, do not establish future edge, and must not be used to "
            "tune parameters and then claim independent validation. A genuinely prospective "
            "holdout requires freezing the strategy and recording future shadow-paper signals."
        ),
        "promotion_decision": "NOT_AUTOMATIC; human review and prospective shadow-paper evidence required",
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
    }
    print(json.dumps(output, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
