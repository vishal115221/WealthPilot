"""Full-universe NSE multi-strategy scan orchestration.

This module deliberately has no arbitrary symbol cap or top-N liquidity filter.
Run it as a background job: historical requests for the complete catalogue
can take several minutes and must respect Zerodha rate limits.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from instruments.models import AssetClass, InstrumentType, Market
from scanner.adaptive_strategy import classify_market_regime, rank_adaptive_candidates
from scanner.opportunity_pipeline import add_intraday_strategy_features, scan_candle_batch
from scanner.strategy_engine import list_strategies

IST = ZoneInfo("Asia/Kolkata")
DATA_SOURCE = "Zerodha Kite historical candles"


def eligible_nse_cash_symbols(instruments):
    """Return all active NSE cash equities from the supplied instrument master."""
    symbols = set()
    for item in instruments:
        if not getattr(item, "active", False):
            continue
        market = getattr(item, "market", None)
        if market not in (Market.INDIA, "INDIA"):
            continue
        if str(getattr(item, "exchange", "")).upper() != "NSE":
            continue
        if str(getattr(item, "segment", "")).upper() != "CASH":
            continue
        instrument_type = getattr(item, "instrument_type", None)
        instrument_type = getattr(instrument_type, "value", instrument_type)
        asset_class = getattr(item, "asset_class", None)
        asset_class = getattr(asset_class, "value", asset_class)
        if instrument_type != InstrumentType.SPOT.value or asset_class != AssetClass.EQUITY.value:
            continue
        symbol = str(getattr(item, "provider_symbol", None) or item.symbol).strip().upper()
        if symbol:
            symbols.add(symbol)
    return sorted(symbols)


def add_relative_strength(stock_frame, benchmark_frame):
    """Add aligned 20-session stock-minus-benchmark return to daily candles."""
    stock = stock_frame.copy()
    stock_return = pd.to_numeric(stock["Close"], errors="coerce").pct_change(20) * 100
    benchmark_return = pd.to_numeric(
        benchmark_frame["Close"], errors="coerce"
    ).pct_change(20) * 100
    stock["RelativeStrength"] = stock_return - benchmark_return.reindex(stock.index)
    if stock["RelativeStrength"].dropna().empty:
        raise ValueError("Insufficient overlapping daily candles for relative strength.")
    return stock


def run_full_nse_multi_strategy_scan(
    instruments,
    *,
    candle_fetcher=None,
    benchmark_frame=None,
    strategy_performance=None,
    progress_callback=None,
    preference_db_path=None,
    capability_db_path=None,
):
    """Fetch every eligible symbol and evaluate all registered swing/intraday rules.

    candle_fetcher(symbol, period, interval) must return normalized Zerodha OHLCV.
    Fetch failures are isolated by symbol and horizon. No top-N cutoff is applied.
    """
    from config.capabilities import require_capability
    from data.providers.zerodha_provider import ZerodhaMarketDataProvider

    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capability("strategy.swing", **capability_kwargs)
    require_capability("strategy.intraday", **capability_kwargs)
    require_capability("segment.nse_cash", **capability_kwargs)

    symbols = eligible_nse_cash_symbols(instruments)
    if not symbols:
        raise ValueError("No active NSE cash equities found. Refresh the Zerodha NSE catalogue.")

    if candle_fetcher is None:
        provider = ZerodhaMarketDataProvider()
        candle_fetcher = lambda symbol, period, interval: provider.get_historical_candles(
            symbol, period=period, interval=interval, exchange="NSE",
            capability_db_path=capability_db_path,
        )

    daily_frames, intraday_frames, fetch_errors = {}, {}, []
    for index, symbol in enumerate(symbols, start=1):
        try:
            daily = candle_fetcher(symbol, "6mo", "1d")
            if not isinstance(daily, pd.DataFrame) or daily.empty:
                raise ValueError("No daily OHLCV candles returned.")
            if benchmark_frame is not None:
                daily = add_relative_strength(daily, benchmark_frame)
            daily_frames[symbol] = daily
        except Exception as exc:
            fetch_errors.append({"symbol": symbol, "horizon": "SWING", "error": str(exc)})
        try:
            intraday = candle_fetcher(symbol, "5d", "5m")
            intraday_frames[symbol] = add_intraday_strategy_features(intraday)
        except Exception as exc:
            fetch_errors.append({"symbol": symbol, "horizon": "INTRADAY", "error": str(exc)})
        if progress_callback is not None:
            progress_callback({
                "completed": index, "total": len(symbols), "symbol": symbol,
                "daily_fetched": len(daily_frames),
                "intraday_fetched": len(intraday_frames),
            })

    empty = {
        "strategies_evaluated": 0, "candidates": [], "errors": [],
    }
    swing = scan_candle_batch(
        daily_frames, horizon="SWING", data_source=DATA_SOURCE,
        preference_db_path=preference_db_path,
        capability_db_path=capability_db_path, all_strategies=True,
    ) if daily_frames else empty
    intraday = scan_candle_batch(
        intraday_frames, horizon="INTRADAY", data_source=DATA_SOURCE,
        preference_db_path=preference_db_path,
        capability_db_path=capability_db_path, all_strategies=True,
    ) if intraday_frames else empty

    regime = classify_market_regime(benchmark_frame) if benchmark_frame is not None else {
        "regime": "UNCLASSIFIED", "confidence": 0.0,
        "reason": "No benchmark candle frame supplied.", "research_only": True,
    }
    ranked = rank_adaptive_candidates(
        swing["candidates"] + intraday["candidates"],
        regime,
        strategy_performance=strategy_performance,
    )
    return {
        "status": "COMPLETED" if not fetch_errors else "COMPLETED_WITH_DATA_ERRORS",
        "universe_count": len(symbols),
        "symbols_daily_fetched": len(daily_frames),
        "symbols_intraday_fetched": len(intraday_frames),
        "symbols_with_any_data": len(set(daily_frames) | set(intraday_frames)),
        "symbols_with_no_data": sorted(set(symbols) - set(daily_frames) - set(intraday_frames)),
        "strategies_available": [item["strategy_id"] for item in list_strategies()],
        "strategies_evaluated": swing["strategies_evaluated"] + intraday["strategies_evaluated"],
        "strategy_evaluation_errors": swing["errors"] + intraday["errors"],
        "market_regime": regime,
        "candidate_count": len(ranked),
        "candidates": ranked,
        "fetch_errors": fetch_errors,
        "completed_at": datetime.now(IST).isoformat(),
        "data_source": DATA_SOURCE,
        "universe_scope": "All active NSE cash-equity instruments in refreshed Zerodha catalogue",
        "adaptive_ranking": True,
        "strategy_preferences_ignored": True,
        "research_only": True,
        "approval_eligible": False,
        "execution_performed": False,
        "note": "Every catalogue symbol was attempted. Missing data is reported. Regime priors adjust ranking but never disable strategy evaluation. Historical strategy evidence is used only when at least 30 out-of-sample trades are supplied.",
    }
