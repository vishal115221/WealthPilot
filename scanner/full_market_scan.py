"""Full-universe, single-horizon NSE cash-equity research scans.

Intraday and Swing are deliberately isolated: each run fetches only the
candle interval and evaluates only the strategies for its selected horizon.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime
from threading import local
import time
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



def discover_quote_candidates(symbols, quote_result):
    """High-recall quote screen across the complete supplied universe.

    Uses independent activity pathways (absolute move, last-vs-average-price,
    proximity to session extremes, and cross-sectional activity ranks). There
    is deliberately no fixed candidate-count ceiling. This is a discovery
    screen, not a guarantee that every future winner can be predicted.
    """
    quotes = quote_result.get("quotes", {}) if isinstance(quote_result, dict) else {}
    rows = []
    unresolved_symbols = []
    for symbol in symbols:
        quote = quotes.get(f"NSE:{symbol}") or quotes.get(symbol)
        if not isinstance(quote, dict):
            unresolved_symbols.append(symbol)
            continue
        try:
            last = float(quote.get("last_price") or 0)
            average = float(quote.get("average_price") or 0)
            volume = float(quote.get("volume") or 0)
            ohlc = quote.get("ohlc") or {}
            open_price = float(ohlc.get("open") or 0)
            high = float(ohlc.get("high") or 0)
            low = float(ohlc.get("low") or 0)
            net_change = float(quote.get("change") or 0)
            previous_close = last - net_change
            change_pct = net_change / previous_close * 100 if previous_close > 0 else 0.0
        except (TypeError, ValueError, ZeroDivisionError):
            unresolved_symbols.append(symbol)
            continue
        if last <= 0 or volume < 0:
            unresolved_symbols.append(symbol)
            continue
        avg_gap = abs(last / average - 1) * 100 if average > 0 else 0.0
        open_gap = abs(last / open_price - 1) * 100 if open_price > 0 else 0.0
        high_gap = abs(last / high - 1) * 100 if high > 0 else 100.0
        low_gap = abs(last / low - 1) * 100 if low > 0 else 100.0
        near_extreme = min(high_gap, low_gap) <= 1.5
        rows.append({
            "symbol": symbol, "last_price": last, "volume": volume,
            "change_pct": change_pct, "average_price_gap_pct": avg_gap,
            "open_gap_pct": open_gap, "near_session_extreme": near_extreme,
        })

    if not rows:
        return [], {
            "quoted_symbols": 0, "selected_symbols": 0, "pathway_counts": {},
            "unresolved_quote_symbols": sorted(set(unresolved_symbols)),
            "quote_screen_complete": bool(
                isinstance(quote_result, dict)
                and quote_result.get("complete")
                and not unresolved_symbols
            ),
            "quote_batch_errors": quote_result.get("batch_errors", [])
            if isinstance(quote_result, dict) else [],
        }

    # Percentile cutoffs are adaptive to the day's cross-sectional distribution.
    def percentile(values, q):
        return float(pd.Series(values, dtype="float64").quantile(q))

    move_cut = percentile([abs(x["change_pct"]) for x in rows], 0.90)
    avg_cut = percentile([x["average_price_gap_pct"] for x in rows], 0.90)
    volume_cut = percentile([x["volume"] for x in rows], 0.90)
    selected = set()
    pathways = {"absolute_move": 0, "price_vs_average": 0,
                "session_extreme": 0, "relative_volume": 0}
    for row in rows:
        symbol = row["symbol"]
        if abs(row["change_pct"]) >= max(0.5, move_cut):
            selected.add(symbol)
            pathways["absolute_move"] += 1
        if row["average_price_gap_pct"] >= max(0.5, avg_cut):
            selected.add(symbol)
            pathways["price_vs_average"] += 1
        if row["near_session_extreme"] and row["open_gap_pct"] >= 0.25:
            selected.add(symbol)
            pathways["session_extreme"] += 1
        if row["volume"] > 0 and row["volume"] >= volume_cut:
            selected.add(symbol)
            pathways["relative_volume"] += 1

    # Preserve a broad baseline for thin/quiet sessions; never truncate to top N.
    if len(selected) < max(50, int(len(rows) * 0.05)):
        selected.update(
            row["symbol"] for row in sorted(
                rows, key=lambda x: (x["volume"], abs(x["change_pct"]), x["symbol"]),
                reverse=True,
            )[:max(50, int(len(rows) * 0.05))]
        )
    return sorted(selected), {
        "quoted_symbols": len(rows), "selected_symbols": len(selected),
        "pathway_counts": pathways,
        "quote_screen_complete": bool(quote_result.get("complete")) and not unresolved_symbols,
        "unresolved_quote_symbols": sorted(set(unresolved_symbols)),
        "quote_batch_errors": quote_result.get("batch_errors", []),
    }


def add_relative_strength(stock_frame, benchmark_frame):
    """Add aligned 20-session stock-minus-benchmark return where overlap exists.

    A stock with insufficient overlapping history must not abort the full
    universe scan. Its RelativeStrength remains NaN, which makes only the
    relative-strength strategy ineligible for that symbol; other swing
    strategies can still evaluate its available OHLCV history.
    """
    stock = stock_frame.copy()
    stock_return = pd.to_numeric(stock["Close"], errors="coerce").pct_change(20) * 100
    benchmark_return = pd.to_numeric(benchmark_frame["Close"], errors="coerce").pct_change(20) * 100
    stock["RelativeStrength"] = stock_return - benchmark_return.reindex(stock.index)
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
    quote_fetcher=None,
    max_workers=4,
):
    """Scan the complete NSE cash universe using bounded historical I/O workers."""
    from config.capabilities import require_capability
    from data.providers.zerodha_provider import ZerodhaMarketDataProvider

    selected_horizon = str(horizon or "").strip().upper()
    if selected_horizon not in HORIZON_CONFIG:
        raise ValueError("horizon must be INTRADAY or SWING.")
    if isinstance(max_workers, bool) or not isinstance(max_workers, int) or not 1 <= max_workers <= 8:
        raise ValueError("max_workers must be an integer between 1 and 8.")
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
    # Download the NSE instrument master once and share its immutable token map
    # with workers. Without this, each worker downloads/resolves the full master
    # independently before its first candle request.
    instrument_tokens = {}
    instrument_master_error = None
    if provider is not None:
        try:
            master = provider.get_instruments("NSE")
            if {"tradingsymbol", "instrument_token"}.issubset(master.columns):
                instrument_tokens = {
                    str(row.tradingsymbol).strip().upper(): int(row.instrument_token)
                    for row in master[["tradingsymbol", "instrument_token"]].itertuples(index=False)
                    if str(row.tradingsymbol).strip() and int(row.instrument_token) > 0
                }
            else:
                instrument_master_error = "NSE instrument master lacks tradingsymbol/instrument_token columns."
        except Exception as exc:
            instrument_master_error = f"{type(exc).__name__}: {str(exc)[:200]}"

    quote_screen = None
    scan_symbols = symbols
    if quote_fetcher is None and provider is not None:
        quote_fetcher = lambda batch: provider.get_quotes_batched(
            batch, exchange="NSE", batch_size=500,
            capability_db_path=capability_db_path,
            progress_callback=(
                lambda state: progress_callback(state)
                if progress_callback is not None else None
            ),
        )
    if quote_fetcher is not None:
        try:
            try:
                quote_result = quote_fetcher(
                    symbols,
                    progress_callback=(
                        lambda state: progress_callback(state)
                        if progress_callback is not None else None
                    ),
                )
            except TypeError as callback_error:
                # Preserve compatibility with injected one-argument test/data adapters.
                if "progress_callback" not in str(callback_error):
                    raise
                quote_result = quote_fetcher(symbols)
            scan_symbols, quote_screen = discover_quote_candidates(symbols, quote_result)
            # Missing, malformed, or batch-failed quote symbols remain eligible
            # for historical analysis. This preserves recall without throwing
            # away the useful quote screen and refetching every quoted symbol.
            unresolved = quote_screen.get("unresolved_quote_symbols") or []
            scan_symbols = sorted(set(scan_symbols).union(unresolved))
            quote_screen["partial_quote_coverage"] = not quote_screen.get(
                "quote_screen_complete", False
            )
            quote_screen["fallback_to_full_universe"] = len(scan_symbols) == len(symbols)
            if not scan_symbols:
                # Fail open if the quote screen yielded no safe historical scope.
                scan_symbols = symbols
                quote_screen["fallback_to_full_universe"] = True
        except Exception as exc:
            quote_screen = {
                "quote_screen_complete": False,
                "quote_screen_error": f"{type(exc).__name__}: {str(exc)[:240]}",
                "unresolved_quote_symbols": list(symbols),
                "partial_quote_coverage": True,
                "fallback_to_full_universe": True,
            }
            scan_symbols = symbols

    if candle_fetcher is None:
        # Each worker owns its own KiteConnect client/session. Sharing a single
        # requests.Session across threads is avoided. Provider-level pacing is
        # shared process-wide, so parallel workers cannot burst the API.
        worker_state = local()

        def candle_fetcher(symbol, period, interval):
            worker_provider = getattr(worker_state, "provider", None)
            if worker_provider is None:
                # Defaults are the production policy; constructing without
                # kwargs also keeps lightweight injected provider adapters usable.
                worker_provider = ZerodhaMarketDataProvider()
                worker_state.provider = worker_provider
            token = instrument_tokens.get(str(symbol).strip().upper())
            if token is None and instrument_tokens:
                raise LookupError(f"No NSE instrument token found for {symbol}.")
            return worker_provider.get_historical_candles(
                symbol, period=period, interval=interval, exchange="NSE",
                capability_db_path=capability_db_path,
                instrument_token=token,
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
    total_symbols = len(scan_symbols)

    def fetch_one(symbol):
        try:
            frame = candle_fetcher(symbol, config["period"], config["interval"])
            if not isinstance(frame, pd.DataFrame) or frame.empty:
                raise ValueError(f"No {selected_horizon.lower()} OHLCV candles returned.")
            return symbol, frame, None
        except Exception as exc:
            return symbol, None, exc

    # Streamlit progress callbacks are invoked only by the main thread. Worker
    # threads perform network I/O and return results; this avoids unsafe UI calls.
    if progress_callback is not None:
        progress_callback({
            "stage": "HISTORICAL_ANALYSIS_START",
            "completed": 0, "total": total_symbols, "symbols_fetched": 0,
            "horizon": selected_horizon, "workers": max_workers,
        })

    completed = 0
    with ThreadPoolExecutor(
        max_workers=max_workers, thread_name_prefix="wealthpilot-history"
    ) as executor:
        pending_symbols = iter(scan_symbols)
        futures = {}

        def submit_next():
            try:
                symbol = next(pending_symbols)
            except StopIteration:
                return False
            futures[executor.submit(fetch_one, symbol)] = {
                "symbol": symbol, "started_at": time.monotonic(),
            }
            return True

        for _ in range(min(max_workers, len(scan_symbols))):
            submit_next()
        while futures:
            done, _ = wait(tuple(futures), timeout=1.0, return_when=FIRST_COMPLETED)
            if not done:
                if progress_callback is not None:
                    now_monotonic = time.monotonic()
                    inflight = [
                        {
                            "symbol": item["symbol"],
                            "elapsed_seconds": round(now_monotonic - item["started_at"], 1),
                        }
                        for item in futures.values()
                    ]
                    progress_callback({
                        "stage": "HISTORICAL_ANALYSIS_HEARTBEAT",
                        "completed": completed, "total": total_symbols,
                        "symbols_fetched": len(frames),
                        "failed": len(fetch_errors), "horizon": selected_horizon,
                        "workers": max_workers, "inflight": inflight,
                        "longest_request_seconds": max(
                            (item["elapsed_seconds"] for item in inflight), default=0,
                        ),
                    })
                continue
            for future in done:
                futures.pop(future)
                symbol, frame, error = future.result()
                completed += 1
                submit_next()
                if error is not None:
                    fetch_errors.append({
                        "symbol": symbol, "horizon": selected_horizon, "error": str(error)
                    })
                else:
                    if selected_horizon == "INTRADAY":
                        frame = add_intraday_strategy_features(frame)
                    elif benchmark_frame is not None:
                        frame = add_relative_strength(frame, benchmark_frame)
                    frames[symbol] = frame

                if progress_callback is not None:
                    progress_callback({
                        "stage": "HISTORICAL_ANALYSIS",
                        "completed": completed, "total": total_symbols,
                        "symbol": symbol, "symbols_fetched": len(frames),
                        "failed": len(fetch_errors), "workers": max_workers,
                        "horizon": selected_horizon,
                    })

    # Keep downstream evaluation and result serialization deterministic even
    # though network requests complete in arbitrary order.
    frames = dict(sorted(frames.items()))
    fetch_errors.sort(key=lambda item: item["symbol"])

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
            "candidates": candidates,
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
                progress_callback=progress_callback,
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
        "quote_screen": quote_screen,
        "instrument_master_symbols": len(instrument_tokens),
        "instrument_master_error": instrument_master_error,
        "quote_screened_count": (quote_screen or {}).get("quoted_symbols", 0),
        "historical_analysis_universe_count": len(scan_symbols),
        "symbols_fetched": len(frames),
        "symbols_not_selected_for_history": sorted(set(symbols) - set(scan_symbols)),
        "symbols_with_no_data": sorted(set(scan_symbols) - set(frames)),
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
        "ai_candidate_scope": ai_result.get("ai_candidate_scope", 0) if ai_result else 0,
        "ai_candidate_total": ai_result.get("ai_candidate_total", 0) if ai_result else 0,
        "ai_batches_completed": ai_result.get("ai_batches_completed", 0) if ai_result else 0,
        "ai_batches_total": ai_result.get("ai_batches_total", 0) if ai_result else 0,
        "ai_analysis_complete": ai_result.get("ai_analysis_complete", False) if ai_result else False,
        "ai_global_ranking_complete": ai_result.get("ai_global_ranking_complete", False) if ai_result else False,
        "ai_global_shortlist_complete": ai_result.get("ai_global_shortlist_complete", False) if ai_result else False,
        "ai_batch_summaries": ai_result.get("ai_batch_summaries", []) if ai_result else [],
        "strategy_preferences_ignored": True,
        "research_only": True,
        "approval_eligible": False,
        "execution_performed": False,
        "note": f"All {len(symbols)} eligible catalogue symbols were quote-screened when quote data was available; {len(scan_symbols)} were selected for {selected_horizon} historical strategy analysis. Quote-screen incompleteness and historical data errors are reported. Research only; no orders are placed.",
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
