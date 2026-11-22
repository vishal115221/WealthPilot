"""End-to-end real-data baseline run for WealthPilot's existing swing portfolio."""
from __future__ import annotations

from scanner.historical_research_data import load_historical_research_dataset
from scanner.swing_portfolio_backtest import evaluate_swing_portfolio
from config.capabilities import require_capability


def run_historical_swing_baseline(
    provider,
    symbols: list[str] | tuple[str, ...],
    *,
    benchmark_symbol: str = "^NSEI",
    period: str = "5y",
    interval: str = "1d",
    minimum_candles: int = 252,
    initial_capital: float = 60_000.0,
    round_trip_cost_bps: float = 20.0,
    holding_sessions: int = 20,
    risk_per_trade_pct: float = 0.5,
    max_positions: int = 3,
    allow_partial_universe: bool = False,
) -> dict:
    """Load provider history and run the currently implemented swing baseline.

    This is an actual deterministic strategy evaluation, not an AI-created
    challenger. It does not send orders or approve strategies for deployment.
    """
    require_capability("research.backtesting")
    require_capability("strategy.swing")
    dataset = load_historical_research_dataset(
        provider,
        symbols,
        benchmark_symbol=benchmark_symbol,
        period=period,
        interval=interval,
        minimum_candles=minimum_candles,
        allow_partial_universe=allow_partial_universe,
    )
    portfolio = evaluate_swing_portfolio(
        dataset["histories"],
        initial_capital=initial_capital,
        round_trip_cost_bps=round_trip_cost_bps,
        holding_sessions=holding_sessions,
        risk_per_trade_pct=risk_per_trade_pct,
        max_positions=max_positions,
        benchmark=dataset["benchmark"],
    )
    config = {
        "universe": "NSE_EQUITY",
        "symbols": dataset["loaded_symbols"],
        "timeframe": interval,
        "start_date": portfolio["date_start"],
        "end_date": portfolio["date_end"],
        "initial_capital": float(initial_capital),
        "execution_model": "completed_close_signal_next_session_open",
        "round_trip_cost_bps": float(round_trip_cost_bps),
        "holding_sessions": int(holding_sessions),
        "risk_per_trade_pct": float(risk_per_trade_pct),
        "max_positions": int(max_positions),
        "benchmark_symbol": dataset["benchmark_symbol"],
    }
    return {
        "strategy": "CURRENT_SWING_BASELINE",
        "provider": dataset["provider"],
        "data_period": dataset["period"],
        "data_interval": dataset["interval"],
        "fetched_at_utc": dataset["fetched_at_utc"],
        "data_manifest": dataset["manifest"],
        "requested_symbols": dataset["requested_symbols"],
        "loaded_symbols": dataset["loaded_symbols"],
        "missing_symbols": dataset["missing_symbols"],
        "data_quality_notes": dataset["data_quality_notes"],
        "config": config,
        "portfolio": portfolio,
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
        "interpretation_warning": (
            "This run evaluates only the existing deterministic swing strategy. "
            "It is not a candidate-versus-baseline experiment and does not prove "
            "that a proposed AI-generated strategy works. Provider-adjusted data, "
            "survivorship bias, point-in-time universe membership, liquidity, "
            "corporate actions and realistic fills require separate review."
        ),
    }
