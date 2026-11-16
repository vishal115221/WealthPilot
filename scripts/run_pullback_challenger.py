"""Run a same-data, same-risk portfolio comparison for the pullback challenger."""
from __future__ import annotations

import argparse
import json

from data.providers.zerodha_provider import ZerodhaMarketDataProvider
from scanner.historical_research_data import load_historical_research_dataset
from scanner.pullback_swing_backtest import evaluate_pullback_swing_history
from scanner.swing_portfolio_backtest import evaluate_swing_portfolio


def build_parser():
    parser = argparse.ArgumentParser(
        description="Compare the current swing baseline with a 20-EMA pullback challenger."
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
    return parser


def _summary(result):
    return result["summary"]


def main(argv=None):
    args = build_parser().parse_args(argv)
    symbols = [value.strip().upper() for value in args.symbols.split(",") if value.strip()]
    if not symbols:
        raise SystemExit("--symbols must contain at least one symbol.")

    dataset = load_historical_research_dataset(
        ZerodhaMarketDataProvider(),
        symbols,
        benchmark_symbol=args.benchmark,
        period=args.period,
        interval=args.interval,
        minimum_candles=args.minimum_candles,
    )
    shared = {
        "initial_capital": args.capital,
        "round_trip_cost_bps": args.cost_bps,
        "holding_sessions": args.holding_sessions,
        "risk_per_trade_pct": args.risk_per_trade_pct,
        "max_positions": args.max_positions,
        "benchmark": dataset["benchmark"],
    }
    baseline = evaluate_swing_portfolio(dataset["histories"], **shared)
    challenger = evaluate_swing_portfolio(
        dataset["histories"],
        strategy_evaluator=evaluate_pullback_swing_history,
        **shared,
    )
    output = {
        "experiment": "EXPLORATORY_FULL_PERIOD_PULLBACK_VS_CURRENT_BASELINE",
        "provider": dataset["provider"],
        "fetched_at_utc": dataset["fetched_at_utc"],
        "symbols": dataset["loaded_symbols"],
        "benchmark": dataset["benchmark_symbol"],
        "period": args.period,
        "interval": args.interval,
        "assumptions": {
            "initial_capital": args.capital,
            "round_trip_cost_bps": args.cost_bps,
            "holding_sessions": args.holding_sessions,
            "risk_per_trade_pct": args.risk_per_trade_pct,
            "max_positions": args.max_positions,
            "execution_model": "completed_daily_close_signal_next_session_open",
        },
        "data_manifest": dataset["manifest"],
        "current_baseline": _summary(baseline),
        "pullback_challenger": _summary(challenger),
        "comparison": {
            "total_return_difference_percentage_points": round(
                _summary(challenger)["total_return_pct"] - _summary(baseline)["total_return_pct"], 3
            ),
            "profit_factor_difference": (
                round(_summary(challenger)["profit_factor"] - _summary(baseline)["profit_factor"], 3)
                if _summary(challenger)["profit_factor"] is not None
                and _summary(baseline)["profit_factor"] is not None else None
            ),
        },
        "research_status": "EXPLORATORY_ONLY_NOT_VALIDATED",
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
        "warning": (
            "This full-period comparison is exploratory and is not out-of-sample evidence. "
            "Do not tune parameters on this result. A separate chronological train/validation/"
            "untouched-test and walk-forward evaluation is required before paper-trading review. "
            "Provider-adjusted prices, survivorship bias, point-in-time universe membership, "
            "liquidity and realistic fills remain limitations."
        ),
    }
    print(json.dumps(output, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
