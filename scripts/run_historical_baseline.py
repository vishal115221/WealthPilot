"""Command-line entry point for a real-data swing baseline research run.

Example:
python -m scripts.run_historical_baseline --symbols RELIANCE.NS,TCS.NS,INFY.NS
"""
from __future__ import annotations

import argparse
import json

from data.providers.yfinance_provider import YFinanceProvider
from data.providers.zerodha_provider import ZerodhaMarketDataProvider
from scanner.historical_swing_research import run_historical_swing_baseline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run WealthPilot's current swing baseline on historical market data."
    )
    parser.add_argument(
        "--symbols", required=True,
        help="Comma-separated Yahoo Finance tickers, e.g. RELIANCE.NS,TCS.NS,INFY.NS",
    )
    parser.add_argument(
        "--provider", choices=("zerodha", "yfinance"), default="zerodha",
        help="Historical data provider (default: zerodha).",
    )
    parser.add_argument(
        "--benchmark", default=None,
        help="Benchmark symbol. Defaults to NIFTY 50 for Zerodha or ^NSEI for Yahoo.",
    )
    parser.add_argument("--period", default="5y", help="Historical lookback period (default: 5y)")
    parser.add_argument("--interval", default="1d", help="Candle interval (default: 1d)")
    parser.add_argument("--capital", type=float, default=60000.0)
    parser.add_argument("--cost-bps", type=float, default=20.0)
    parser.add_argument("--holding-sessions", type=int, default=20)
    parser.add_argument("--risk-per-trade-pct", type=float, default=0.5)
    parser.add_argument("--max-positions", type=int, default=3)
    parser.add_argument("--minimum-candles", type=int, default=252)
    parser.add_argument(
        "--allow-partial-universe", action="store_true",
        help="Continue if one or more requested stock histories fail; failures are reported.",
    )
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    if not symbols:
        raise SystemExit("--symbols must contain at least one ticker.")

    provider = ZerodhaMarketDataProvider() if args.provider == "zerodha" else YFinanceProvider()
    benchmark = args.benchmark or ("NIFTY 50" if args.provider == "zerodha" else "^NSEI")
    result = run_historical_swing_baseline(
        provider,
        symbols,
        benchmark_symbol=benchmark,
        period=args.period,
        interval=args.interval,
        minimum_candles=args.minimum_candles,
        initial_capital=args.capital,
        round_trip_cost_bps=args.cost_bps,
        holding_sessions=args.holding_sessions,
        risk_per_trade_pct=args.risk_per_trade_pct,
        max_positions=args.max_positions,
        allow_partial_universe=args.allow_partial_universe,
    )
    output = {
        "strategy": result["strategy"],
        "provider": result["provider"],
        "fetched_at_utc": result["fetched_at_utc"],
        "config": result["config"],
        "loaded_symbols": result["loaded_symbols"],
        "missing_symbols": result["missing_symbols"],
        "data_manifest": result["data_manifest"],
        "portfolio_summary": result["portfolio"]["summary"],
        "trades": len(result["portfolio"]["trades"]),
        "research_only": result["research_only"],
        "live_trading_approved": result["live_trading_approved"],
        "execution_performed": result["execution_performed"],
        "interpretation_warning": result["interpretation_warning"],
    }
    print(json.dumps(output, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
