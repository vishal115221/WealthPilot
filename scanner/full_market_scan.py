"""Full-universe, single-horizon NSE cash-equity research scans.

Intraday and Swing are deliberately isolated: each run fetches only the
candle interval and evaluates only the strategies for its selected horizon.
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
HORIZON_CONFIG = {
    "INTRADAY": {"period": "5d", "interval": "5m", "capability": "strategy.intraday"},
    "SWING": {"period": "6mo", "interval": "1d", "capability": "strategy.swing"},
}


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
    benchmark_return = pd.to_numeric(benchmark_frame["Close"], errors="coerce").pct_change(20) * 100
    stock["RelativeStrength"] = stock_return - benchmark_return.reindex(stock.index)
    if stock["RelativeStrength"].dropna().empty:
        raise ValueError("Insufficient overlapping daily candles for relative strength.")
    return stock


def run_full_nse_horizon_scan(
    instruments,
    *,
    horizon,
    candle_fetcher=None,
    benchmark_frame=None,
    strategy_performance=None,
    progress_callback=None,
    preference_db_path=None,
    capability_db_path=None,
    ai_service=None,
    estimated_ai_cost_inr=0.0,
    chart_review_limit=3,
):
    """Scan the complete NSE cash universe for exactly one horizon."""
    from config.capabilities import require_capability
    from data.providers.zerodha_provider import ZerodhaMarketDataProvider

    selected_horizon = str(horizon or "").strip().upper()
    if selected_horizon not in HORIZON_CONFIG:
        raise ValueError("horizon must be INTRADAY or SWING.")
    config = HORIZON_CONFIG[selected_horizon]
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capability(config["capability"], **capability_kwargs)
    require_capability("segment.nse_cash", **capability_kwargs)

    symbols = eligible_nse_cash_symbols(instruments)
    if not symbols:
        raise ValueError("No active NSE cash equities found. Refresh the Zerodha NSE catalogue.")

    # An injected candle_fetcher is a complete data-source override (used by
    # tests and offline runs). Only construct the authenticated Zerodha provider
    # when the scanner itself owns data retrieval.
    provider = ZerodhaMarketDataProvider() if candle_fetcher is None else None

    if candle_fetcher is None:
        candle_fetcher = lambda symbol, period, interval: provider.get_historical_candles(
            symbol, period=period, interval=interval, exchange="NSE",
            capability_db_path=capability_db_path,
        )

    benchmark_error = None
    if selected_horizon == "SWING" and benchmark_frame is None and provider is not None:
        try:
            # NSE index instrument is available in the NSE instrument master.
            benchmark_frame = provider.get_historical_candles(
                "NIFTY 50", period=config["period"], interval="1d",
                exchange="NSE", capability_db_path=capability_db_path,
            )
            if benchmark_frame is None or benchmark_frame.empty:
                raise ValueError("NIFTY 50 returned no daily candles.")
        except Exception as exc:
            # Stock scan remains useful, but regime/relative-strength are explicitly unavailable.
            benchmark_error = str(exc)
            benchmark_frame = None

    frames, fetch_errors = {}, []
    for index, symbol in enumerate(symbols, start=1):
        try:
            frame = candle_fetcher(symbol, config["period"], config["interval"])
            if not isinstance(frame, pd.DataFrame) or frame.empty:
                raise ValueError(f"No {selected_horizon.lower()} OHLCV candles returned.")
            if selected_horizon == "INTRADAY":
                frame = add_intraday_strategy_features(frame)
            elif benchmark_frame is not None:
                frame = add_relative_strength(frame, benchmark_frame)
            frames[symbol] = frame
        except Exception as exc:
            fetch_errors.append({"symbol": symbol, "horizon": selected_horizon, "error": str(exc)})
        if progress_callback is not None:
            progress_callback({
                "completed": index, "total": len(symbols), "symbol": symbol,
                "symbols_fetched": len(frames), "horizon": selected_horizon,
            })

    scan = scan_candle_batch(
        frames, horizon=selected_horizon, data_source=DATA_SOURCE,
        preference_db_path=preference_db_path,
        capability_db_path=capability_db_path, all_strategies=True,
    ) if frames else {"strategies_evaluated": 0, "candidates": [], "errors": []}

    regime = None
    candidates = scan["candidates"]
    if selected_horizon == "SWING":
        regime = classify_market_regime(benchmark_frame) if benchmark_frame is not None else {
            "regime": "UNCLASSIFIED", "confidence": 0.0,
            "reason": "No benchmark candle frame supplied.", "research_only": True,
        }
        candidates = rank_adaptive_candidates(
            candidates, regime, strategy_performance=strategy_performance,
        )
    else:
        # Intraday ranking remains intraday-only; do not mix in daily swing signals.
        candidates = sorted(
            candidates,
            key=lambda item: (
                float(getattr(item.get("signal"), "score", 0)),
                item.get("strategy_id", ""),
                getattr(item.get("signal"), "symbol", ""),
            ),
            reverse=True,
        )

    # Generate deterministic chart + OHLCV structure reviews for the strongest
    # unique symbols. The image is rendered locally; no vision API is called.
    chart_reviews = []
    if isinstance(chart_review_limit, bool) or not isinstance(chart_review_limit, int) or not 0 <= chart_review_limit <= 10:
        raise ValueError("chart_review_limit must be an integer from 0 to 10.")
    if chart_review_limit and candidates:
        from ai_layer.market_analyst.service import MarketAnalyst
        analyst = MarketAnalyst()
        reviewed_symbols = set()
        timeframe = "5m" if selected_horizon == "INTRADAY" else "1d"
        for candidate in candidates:
            signal = candidate.get("signal")
            symbol = getattr(signal, "symbol", None) if signal is not None else None
            if not symbol or symbol in reviewed_symbols or symbol not in frames:
                continue
            reviewed_symbols.add(symbol)
            try:
                reviewed = analyst.analyze(
                    frames[symbol], symbol=symbol, timeframe=timeframe,
                    use_vision=False, max_candles=250,
                )
                chart_reviews.append({
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "analysis": reviewed.analysis,
                    "chart_png": reviewed.chart_png,
                    "visual_status": "LOCAL_CHART_AND_OHLCV_ANALYSIS",
                    "research_only": True,
                    "execution_authority": False,
                })
            except Exception as exc:
                chart_reviews.append({
                    "symbol": symbol, "timeframe": timeframe,
                    "visual_status": f"CHART_REVIEW_FAILED: {type(exc).__name__}",
                    "research_only": True, "execution_authority": False,
                })
            if len(chart_reviews) >= chart_review_limit:
                break

    ai_result = None
    if ai_service is not None and candidates:
        from scanner.opportunity_pipeline import analyze_opportunities
        ai_input = {
            "horizon": selected_horizon,
            "candidate_count": len(candidates),
            "candidates": candidates[:25],
            "chart_reviews": [
                {key: value for key, value in review.items() if key != "chart_png"}
                for review in chart_reviews
            ],
            "research_only": True,
            "approval_eligible": False,
            "execution_performed": False,
        }
        try:
            ai_result = analyze_opportunities(
                ai_input, ai_service=ai_service,
                estimated_cost_inr=estimated_ai_cost_inr,
            )
        except Exception as exc:
            ai_result = {
                "ai_analysis_performed": False,
                "ai_error": f"{type(exc).__name__}: {str(exc)[:240]}",
            }

    strategies = [item["strategy_id"] for item in list_strategies(selected_horizon)]
    return {
        "status": "COMPLETED" if not fetch_errors and not scan["errors"] else "COMPLETED_WITH_DATA_ERRORS",
        "horizon": selected_horizon,
        "universe_count": len(symbols),
        "symbols_fetched": len(frames),
        "symbols_with_no_data": sorted(set(symbols) - set(frames)),
        "strategies_available": strategies,
        "strategies_evaluated": scan["strategies_evaluated"],
        "strategy_evaluation_errors": scan["errors"],
        "market_regime": regime,
        "benchmark_symbol": "NIFTY 50" if selected_horizon == "SWING" else None,
        "benchmark_available": bool(benchmark_frame is not None and not benchmark_frame.empty) if selected_horizon == "SWING" else None,
        "benchmark_error": benchmark_error,
        "candidate_count": len(candidates),
        "candidates": candidates,
        "chart_reviews": chart_reviews,
        "chart_review_count": len(chart_reviews),
        "fetch_errors": fetch_errors,
        "completed_at": datetime.now(IST).isoformat(),
        "data_source": DATA_SOURCE,
        "universe_scope": "All active NSE cash-equity instruments in refreshed Zerodha catalogue",
        "adaptive_ranking": selected_horizon == "SWING",
        "ai_analysis_performed": bool(ai_result and ai_result.get("ai_analysis_performed")),
        "ai_error": ai_result.get("ai_error") if ai_result else None,
        "ai_summary": ai_result.get("ai_summary") if ai_result else None,
        "ai_risks": ai_result.get("ai_risks", []) if ai_result else [],
        "ai_uncertainties": ai_result.get("ai_uncertainties", []) if ai_result else [],
        "ai_evidence_refs": ai_result.get("ai_evidence_refs", []) if ai_result else [],
        "ai_candidate_scope": min(len(candidates), 25) if ai_service is not None else 0,
        "strategy_preferences_ignored": True,
        "research_only": True,
        "approval_eligible": False,
        "execution_performed": False,
        "note": f"Only {selected_horizon} strategies were evaluated. Every eligible catalogue symbol was attempted; missing data is reported. Research only; no orders are placed.",
    }


def run_full_nse_multi_strategy_scan(instruments, **kwargs):
    """Backward-compatible legacy wrapper; new dashboard flows use horizon scans."""
    # Kept for existing callers/tests only. The dashboard no longer uses this
    # combined path, preventing Swing and Intraday from being mixed in one view.
    swing = run_full_nse_horizon_scan(instruments, horizon="SWING", **kwargs)
    intraday = run_full_nse_horizon_scan(instruments, horizon="INTRADAY", **kwargs)
    return {
        **intraday,
        "horizon": "COMBINED",
        "symbols_daily_fetched": swing["symbols_fetched"],
        "symbols_intraday_fetched": intraday["symbols_fetched"],
        "strategies_evaluated": swing["strategies_evaluated"] + intraday["strategies_evaluated"],
        "strategies_available": swing["strategies_available"] + intraday["strategies_available"],
        "candidates": swing["candidates"] + intraday["candidates"],
        "candidate_count": swing["candidate_count"] + intraday["candidate_count"],
        "fetch_errors": swing["fetch_errors"] + intraday["fetch_errors"],
        "market_regime": swing["market_regime"],
    }
