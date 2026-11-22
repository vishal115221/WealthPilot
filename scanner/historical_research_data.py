"""Validated historical OHLCV dataset assembly for Strategy Lab research."""
from __future__ import annotations

from datetime import datetime, timezone
import math

import pandas as pd

from data.providers.base import validate_candles
from data.providers.zerodha_provider import ZerodhaMarketDataProvider
from config.capabilities import require_capabilities


def load_historical_research_dataset(
    provider,
    symbols: list[str] | tuple[str, ...],
    *,
    benchmark_symbol: str = "^NSEI",
    period: str = "5y",
    interval: str = "1d",
    minimum_candles: int = 252,
    allow_partial_universe: bool = False,
    capability_db_path=None,
) -> dict:
    """Fetch and validate real provider candles for a reproducible research run.

    This function performs data retrieval only. It does not run a strategy,
    place orders, or imply that provider data is exchange-authoritative.
    """
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capabilities(
        (
            "market.india", "exchange.nse", "segment.nse_cash",
            "research.backtesting", "strategy.swing",
        ),
        **capability_kwargs,
    )
    if not hasattr(provider, "get_historical_candles"):
        raise TypeError("provider must implement get_historical_candles.")
    if not isinstance(symbols, (list, tuple)) or not symbols:
        raise ValueError("symbols must be a non-empty list or tuple.")
    if not isinstance(minimum_candles, int) or minimum_candles < 52:
        raise ValueError("minimum_candles must be an integer of at least 52.")
    if not isinstance(period, str) or not period.strip():
        raise ValueError("period must be a non-empty string.")
    if not isinstance(interval, str) or not interval.strip():
        raise ValueError("interval must be a non-empty string.")

    cleaned = [str(symbol).strip().upper() for symbol in symbols]
    if any(not symbol for symbol in cleaned):
        raise ValueError("symbols cannot contain blank entries.")
    if len(set(cleaned)) != len(cleaned):
        raise ValueError("symbols must be unique.")
    benchmark_symbol = str(benchmark_symbol).strip().upper()
    if not benchmark_symbol:
        raise ValueError("benchmark_symbol is required.")

    provider_name = str(getattr(provider, "name", provider.__class__.__name__))
    fetched_at = datetime.now(timezone.utc).isoformat()
    histories: dict[str, pd.DataFrame] = {}
    failures: dict[str, str] = {}
    manifest: dict[str, dict] = {}

    requested = cleaned + ([benchmark_symbol] if benchmark_symbol not in cleaned else [])
    for symbol in requested:
        try:
            provider_kwargs = {}
            if isinstance(provider, ZerodhaMarketDataProvider) and capability_db_path is not None:
                provider_kwargs["capability_db_path"] = capability_db_path
            raw = provider.get_historical_candles(
                symbol, period=period, interval=interval, **provider_kwargs
            )
            frame = validate_candles(raw)
            if len(frame) < minimum_candles:
                raise ValueError(
                    f"Only {len(frame)} valid candles; {minimum_candles} required."
                )
            if interval in {"1d", "1wk", "1mo"}:
                # Daily-or-higher data should not contain multiple candles
                # for the same calendar date after provider normalisation.
                dates = frame.index.tz_convert("Asia/Kolkata").date
                if pd.Index(dates).duplicated().any():
                    raise ValueError("Multiple candles exist for the same exchange date.")
            histories[symbol] = frame
            manifest[symbol] = {
                "rows": int(len(frame)),
                "start": frame.index.min().isoformat(),
                "end": frame.index.max().isoformat(),
                "columns": list(frame.columns),
            }
        except Exception as exc:
            failures[symbol] = f"{type(exc).__name__}: {exc}"

    missing_symbols = [symbol for symbol in cleaned if symbol not in histories]
    benchmark_ok = benchmark_symbol in histories
    if not benchmark_ok:
        raise ValueError(
            f"Benchmark {benchmark_symbol} could not be loaded: "
            f"{failures.get(benchmark_symbol, 'unknown data error')}"
        )
    if not allow_partial_universe and missing_symbols:
        raise ValueError(
            "Historical data missing for requested symbols: "
            + ", ".join(missing_symbols)
        )
    if not any(symbol in histories for symbol in cleaned):
        raise ValueError("No requested stock histories were successfully loaded.")

    stock_histories = {symbol: histories[symbol] for symbol in cleaned if symbol in histories}
    benchmark = histories[benchmark_symbol]
    return {
        "provider": provider_name,
        "period": period,
        "interval": interval,
        "benchmark_symbol": benchmark_symbol,
        "requested_symbols": cleaned,
        "loaded_symbols": sorted(stock_histories),
        "missing_symbols": missing_symbols,
        "failures": failures,
        "manifest": manifest,
        "histories": stock_histories,
        "benchmark": benchmark,
        "fetched_at_utc": fetched_at,
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
        "data_quality_notes": [
            "OHLCV columns, positive prices, candle bounds, timestamps and duplicates were validated.",
            "Provider-adjusted prices and historical revisions may differ from exchange records.",
            "Missing symbols are not silently ignored unless allow_partial_universe=True.",
            "A successful download is not proof of survivorship-bias-free or point-in-time data.",
            "Confirm data licensing and provider terms before production or redistribution.",
        ],
    }
