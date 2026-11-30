"""Research-only NSE F&O scanner using Zerodha instrument metadata and candles.

Signals are deterministic technical setups, not probabilities or trade instructions.
No broker order API is called from this module.
"""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo
from math import isfinite

import pandas as pd

from config.capabilities import require_capabilities
from instruments.models import AssetClass, InstrumentType, Market, OptionType
from instruments.store import InstrumentStore

HORIZONS = {"INTRADAY": {"period": "5d", "interval": "5m"},
            "SWING": {"period": "6mo", "interval": "1d"}}
MAX_OPTION_SPREAD_PCT = 3.0
IST = ZoneInfo("Asia/Kolkata")


def _quote_timestamp_as_ist(value):
    """Normalize Kite exchange-local quote timestamps to an aware IST ISO string.

    Kite quote timestamps are exchange-local. A naive datetime/string is therefore
    interpreted as IST, never as the workstation timezone. Missing or malformed
    timestamps remain unavailable so proposal creation fails closed.
    """
    if value is None:
        return None
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).strip().replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=IST)
    else:
        stamp = stamp.astimezone(IST)
    return stamp.isoformat()


def _number(value, default=None):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if isfinite(result) else default


def _indicators(frame):
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("No OHLCV candles available.")
    required = {"Open", "High", "Low", "Close", "Volume"}
    if not required.issubset(frame.columns):
        raise ValueError(f"Candles missing required columns: {sorted(required - set(frame.columns))}")
    data = frame.copy().sort_index()
    for column in required:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data = data.dropna(subset=["High", "Low", "Close"])
    if len(data) < 55:
        raise ValueError("At least 55 valid candles are required for the EMA trend filter.")
    close = data["Close"]
    previous = close.shift(1)
    tr = pd.concat([data["High"] - data["Low"],
                    (data["High"] - previous).abs(),
                    (data["Low"] - previous).abs()], axis=1).max(axis=1)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, 1e-12)
    rsi = 100 - 100 / (1 + rs)
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    atr = tr.ewm(alpha=1 / 14, adjust=False).mean()
    prior_high = data["High"].shift(1).rolling(20).max()
    prior_low = data["Low"].shift(1).rolling(20).min()
    out = {"close": _number(close.iloc[-1]), "ema20": _number(ema20.iloc[-1]),
           "ema50": _number(ema50.iloc[-1]), "rsi14": _number(rsi.iloc[-1]),
           "atr14": _number(atr.iloc[-1]), "prior_high20": _number(prior_high.iloc[-1]),
           "prior_low20": _number(prior_low.iloc[-1]), "timestamp": str(data.index[-1])}
    if any(out[k] is None for k in ("close", "ema20", "ema50", "rsi14", "atr14")):
        raise ValueError("Latest candle indicators are incomplete.")
    return out


def classify_underlying(frame):
    """Return a transparent directional setup with ATR-based underlying levels."""
    v = _indicators(frame)
    close, e20, e50, rsi, atr = v["close"], v["ema20"], v["ema50"], v["rsi14"], v["atr14"]
    breakout_up = v["prior_high20"] is not None and close > v["prior_high20"]
    breakout_down = v["prior_low20"] is not None and close < v["prior_low20"]
    bullish = close > e20 > e50 and 52 <= rsi <= 75
    bearish = close < e20 < e50 and 25 <= rsi <= 48
    if bullish and (breakout_up or rsi >= 58):
        direction, option_type = "BULLISH", OptionType.CALL
        reason = "EMA20 above EMA50; RSI confirms bullish momentum"
    elif bearish and (breakout_down or rsi <= 42):
        direction, option_type = "BEARISH", OptionType.PUT
        reason = "EMA20 below EMA50; RSI confirms bearish momentum"
    else:
        return {**v, "direction": "NEUTRAL", "option_type": None,
                "reason": "Trend, momentum and breakout filters are not aligned.",
                "score": 0, "underlying_stop": None, "underlying_target": None}
    stop = close - 1.5 * atr if direction == "BULLISH" else close + 1.5 * atr
    target = close + 3 * atr if direction == "BULLISH" else close - 3 * atr
    score = min(75, 60 + (10 if breakout_up or breakout_down else 0)
                + (5 if abs(rsi - 50) >= 15 else 0))
    return {**v, "direction": direction, "option_type": option_type, "reason": reason,
            "score": score, "underlying_stop": round(stop, 2),
            "underlying_target": round(target, 2)}


def _quote_metrics(quote):
    last = _number(quote.get("last_price"))
    volume, oi = _number(quote.get("volume"), 0), _number(quote.get("oi"), 0)
    depth = quote.get("depth") or {}
    bid = _number(((depth.get("buy") or [{}])[0]).get("price"))
    ask = _number(((depth.get("sell") or [{}])[0]).get("price"))
    spread = ((ask - bid) / last * 100) if last and bid is not None and ask is not None and ask >= bid else None
    return last, volume, oi, bid, ask, spread


def _select_contract(contracts, underlying, option_type, today, spot):
    eligible = [x for x in contracts if x.active and x.underlying_symbol == underlying
                and x.expiry and x.expiry >= today and x.option_type == option_type
                and x.instrument_type == InstrumentType.OPTION]
    if not eligible:
        return None
    expiry = min(x.expiry for x in eligible)
    same_expiry = [x for x in eligible if x.expiry == expiry]
    return min(same_expiry, key=lambda x: (abs(float(x.strike) - spot), float(x.strike)))


def scan_fno_universe(store: InstrumentStore, *, horizon="INTRADAY",
                      candle_fetcher, quote_fetcher, today=None, progress_callback=None,
                      capability_db_path=None):
    """Scan every active NSE stock-F&O underlying; dependencies are injectable."""
    horizon = str(horizon).upper()
    if horizon not in HORIZONS:
        raise ValueError("horizon must be INTRADAY or SWING.")
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capabilities(("market.india", "exchange.nse", "segment.nse_cash",
                          "segment.nfo_options", "strategy.options"), **capability_kwargs)
    today = today or date.today()
    contracts = store.list_instruments(market=Market.INDIA, exchange="NFO", active_only=True)
    stock_contracts = [x for x in contracts if x.asset_class == AssetClass.EQUITY
                       and x.instrument_type in (InstrumentType.FUTURE, InstrumentType.OPTION)]
    underlyings = sorted({x.underlying_symbol for x in stock_contracts if x.underlying_symbol})
    if not underlyings:
        raise ValueError("No active stock F&O contracts. Refresh the Zerodha NFO instrument master first.")
    cfg = HORIZONS[horizon]
    results, errors, option_jobs, future_jobs = [], [], [], []
    for i, underlying in enumerate(underlyings, 1):
        try:
            frame = candle_fetcher(underlying, "NSE", "segment.nse_cash", cfg["period"], cfg["interval"])
            signal = classify_underlying(frame)
            row = {"underlying": underlying, "horizon": horizon, "direction": signal["direction"],
                   "score": signal["score"], "spot": signal["close"], "rsi14": round(signal["rsi14"], 2),
                   "ema20": round(signal["ema20"], 2), "ema50": round(signal["ema50"], 2),
                   "underlying_stop": signal["underlying_stop"], "underlying_target": signal["underlying_target"],
                   "reason": signal["reason"], "candle_timestamp": signal["timestamp"],
                   "underlying_atr14": signal["atr14"], "status": "NO_SETUP"}
            if signal["direction"] != "NEUTRAL":
                option = _select_contract(stock_contracts, underlying, signal["option_type"],
                                          today, signal["close"])
                futures = [x for x in stock_contracts if x.underlying_symbol == underlying
                           and x.instrument_type == InstrumentType.FUTURE and x.expiry and x.expiry >= today]
                row["future_contract"] = min(futures, key=lambda x: x.expiry) if futures else None
                # Futures remain research-only; no futures quote collection or entry.
                row["status"] = "DIRECTIONAL_SETUP" if option else "NO_OPTION_CONTRACT"
                if option:
                    option_jobs.append((row, option))
            results.append(row)
        except Exception as exc:
            errors.append({"underlying": underlying, "error": str(exc)})
        if progress_callback:
            progress_callback({"completed": i, "total": len(underlyings), "underlying": underlying})

    premium_history_completed = 0
    for offset in range(0, len(option_jobs), 100):
        batch = option_jobs[offset:offset + 100]
        symbols = [f"NFO:{x.provider_symbol or x.symbol}" for _, x in batch]
        try:
            quotes = quote_fetcher(symbols, "segment.nfo_options")
        except Exception as exc:
            for row, _ in batch:
                row["status"], row["contract_error"] = "QUOTE_UNAVAILABLE", str(exc)
            if progress_callback:
                progress_callback({
                    "stage": "OPTION_QUOTES",
                    "completed": min(offset + len(batch), len(option_jobs)),
                    "total": len(option_jobs),
                    "batch": offset // 100 + 1,
                    "batch_total": (len(option_jobs) + 99) // 100,
                    "error": str(exc)[:200],
                })
            continue
        if progress_callback:
            progress_callback({
                "stage": "OPTION_QUOTES",
                "completed": min(offset + len(batch), len(option_jobs)),
                "total": len(option_jobs),
                "batch": offset // 100 + 1,
                "batch_total": (len(option_jobs) + 99) // 100,
            })
        for row, instrument in batch:
            symbol = f"NFO:{instrument.provider_symbol or instrument.symbol}"
            last, volume, oi, bid, ask, spread = _quote_metrics(quotes.get(symbol) or {})
            if last is None or volume <= 0 or oi <= 0:
                row["status"] = "ILLIQUID_OR_MISSING_QUOTE"
                continue
            if spread is None or spread > MAX_OPTION_SPREAD_PCT:
                row["status"] = "SPREAD_TOO_WIDE_OR_MISSING_DEPTH"
                continue
            try:
                premium_frame = candle_fetcher(instrument.provider_symbol or instrument.symbol,
                                               "NFO", "segment.nfo_options",
                                               cfg["period"], cfg["interval"])
                premium = _indicators(premium_frame)
                entry, atr = last, premium["atr14"]
                stop, target = entry - 1.5 * atr, entry + 3 * atr
                if stop <= 0 or target <= entry:
                    raise ValueError("Premium ATR produced invalid stop/target.")
                row.update({"status": "RESEARCH_CANDIDATE",
                            "recommendation": "BUY CALL" if instrument.option_type == OptionType.CALL else "BUY PUT",
                            "contract_symbol": instrument.provider_symbol or instrument.symbol,
                            "option_contract": instrument,
                            "quote_timestamp": _quote_timestamp_as_ist((quotes.get(symbol) or {}).get("timestamp")),
                            "option_type": instrument.option_type.value, "expiry": instrument.expiry.isoformat(),
                            "strike": float(instrument.strike), "lot_size": instrument.lot_size,
                            "entry_premium": round(entry, 2), "bid": bid, "ask": ask,
                            "spread_pct": round(spread, 3), "volume": int(volume), "open_interest": int(oi),
                            "premium_atr14": round(atr, 3), "premium_stop_loss": round(stop, 2),
                            "premium_target": round(target, 2), "risk_reward": 2.0,
                            "premium_candle_timestamp": premium["timestamp"],
                            "confidence_score": row["score"],
                            "confidence_type": "rule-based confluence score; not probability"})
            except Exception as exc:
                row["status"], row["contract_error"] = "PREMIUM_HISTORY_UNAVAILABLE", str(exc)
            premium_history_completed += 1
            if progress_callback:
                progress_callback({
                    "stage": "OPTION_HISTORY",
                    "completed": premium_history_completed,
                    "total": len(option_jobs),
                    "contract": instrument.provider_symbol or instrument.symbol,
                })

    results.sort(key=lambda x: (x["status"] == "RESEARCH_CANDIDATE", x.get("score", 0)), reverse=True)
    # Keep the scan outcome explainable: each underlying ends in one explicit
    # status, while fetch/classification exceptions are counted separately.
    status_counts = {}
    rejection_examples = {}
    for row in results:
        status = str(row.get("status") or "UNKNOWN")
        status_counts[status] = status_counts.get(status, 0) + 1
        if status != "RESEARCH_CANDIDATE" and len(rejection_examples.get(status, [])) < 3:
            example = {"underlying": row.get("underlying")}
            if row.get("contract_error"):
                example["detail"] = str(row["contract_error"])[:180]
            rejection_examples.setdefault(status, []).append(example)
    return {"horizon": horizon, "universe_count": len(underlyings),
            "setup_count": sum(x["direction"] != "NEUTRAL" for x in results),
            "candidate_count": sum(x["status"] == "RESEARCH_CANDIDATE" for x in results),
            "status_counts": dict(sorted(status_counts.items())),
            "rejection_examples": rejection_examples,
            "results": results, "errors": errors,
            "data_source": "Zerodha Kite; NSE underlying + NFO contract data", "research_only": True}


def analyze_fno_opportunities(
    scan_result: dict,
    *,
    ai_service,
    estimated_cost_inr: float,
    batch_size: int = 25,
    progress_callback=None,
) -> dict:
    """AI-review every qualified option candidate in bounded research batches."""
    if not isinstance(scan_result, dict) or scan_result.get("research_only") is not True:
        raise ValueError("A research-only F&O scan result is required.")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= 50:
        raise ValueError("batch_size must be an integer between 1 and 50.")
    horizon = str(scan_result.get("horizon", "")).upper()
    if horizon not in HORIZONS:
        raise ValueError("F&O AI review requires a SWING or INTRADAY horizon.")
    candidates = [
        row for row in scan_result.get("results", [])
        if isinstance(row, dict) and row.get("status") == "RESEARCH_CANDIDATE"
    ]
    candidates.sort(
        key=lambda row: (
            _number(row.get("confidence_score"), _number(row.get("score"), 0)) or 0,
            str(row.get("underlying") or ""),
        ),
        reverse=True,
    )
    if not candidates:
        return {
            **scan_result,
            "ai_analysis_performed": False,
            "ai_analysis_complete": False,
            "ai_global_ranking_complete": False,
            "ai_global_shortlist_complete": False,
            "ai_candidate_scope": 0,
            "ai_candidate_total": 0,
            "ai_batches_completed": 0,
            "ai_batches_total": 0,
            "ai_note": "No qualified option contracts passed quote, spread and premium-history checks.",
            "approval_eligible": False,
            "execution_performed": False,
        }

    def context_rows(rows):
        return [{
            "symbol": row.get("underlying"),
            "strategy_id": "fno.options",
            "strategy_name": "NSE stock options",
            "horizon": horizon,
            "score": row.get("confidence_score", row.get("score")),
            "direction": row.get("direction"),
            "recommendation": row.get("recommendation"),
            "contract_symbol": row.get("contract_symbol"),
            "expiry": row.get("expiry"),
            "strike": row.get("strike"),
            "entry_reference": row.get("entry_premium"),
            "stop_loss_reference": row.get("premium_stop_loss"),
            "target_reference": row.get("premium_target"),
            "quote_timestamp": row.get("quote_timestamp"),
            "premium_candle_timestamp": row.get("premium_candle_timestamp"),
            "spread_pct": row.get("spread_pct"),
            "volume": row.get("volume"),
            "open_interest": row.get("open_interest"),
            "confidence_type": row.get("confidence_type"),
            "rationale": [row.get("reason")] if row.get("reason") else [],
            "risk_sizing_status": "NOT_SIZED",
            "approval_eligible": False,
        } for row in rows]

    batches = [
        candidates[index:index + batch_size]
        for index in range(0, len(candidates), batch_size)
    ]
    batch_results = []
    evidence_refs, risks, uncertainties = [], [], []
    total_cost = 0.0
    last_budget_snapshot = None
    ai_error = None
    candidate_scope = 0

    for number, batch in enumerate(batches, start=1):
        if progress_callback:
            progress_callback({
                "stage": "AI_CANDIDATE_REVIEW",
                "completed": number - 1,
                "total": len(batches),
                "candidate_scope": candidate_scope,
                "candidate_total": len(candidates),
            })
        try:
            from news_intelligence.service import build_candidate_news_context
            batch_symbols = [str(row.get("underlying") or "").upper() for row in batch]
            news_context = build_candidate_news_context(batch_symbols)
        except Exception as news_error:
            news_context = {
                "status": "UNAVAILABLE",
                "error": f"{type(news_error).__name__}: {str(news_error)[:160]}",
                "events": [],
                "research_only": True,
                "execution_authority": False,
            }
        context = {
            "news_intelligence": news_context,
            "batch_number": number,
            "batch_total": len(batches),
            "candidate_batch_size": len(batch),
            "candidate_total": len(candidates),
            "strategy_candidates": context_rows(batch),
            "instruction": (
                "Compare and rank every qualified option contract in this batch. "
                "Use only supplied spot/premium references, expiry, strike, spread, volume, "
                "open interest and timestamps. Use exact-symbol news_intelligence as a cautious evidence overlay. Surface relevant unverified, negative or mixed events; never treat headlines as confirmed or assume they are not priced in. A DIRECTIONAL_SETUP without a qualified "
                "contract is not an option recommendation. Futures are research metadata only. "
                "Do not invent Greeks, prices, catalysts or probability. State stale/missing "
                "evidence and do not approve, size or execute any trade."
            ),
        }
        try:
            result = ai_service.analyze(
                task="COMPARE_RESEARCH_CANDIDATES",
                signals=[],
                estimated_cost_inr=estimated_cost_inr,
                market_context=context,
            )
        except Exception as exc:
            ai_error = f"Batch {number}/{len(batches)} failed: {type(exc).__name__}: {str(exc)[:240]}"
            break
        refs = list(result.brief.evidence_refs)
        batch_risks = list(result.brief.risks)
        batch_uncertainties = list(result.brief.uncertainties)
        symbols = list(dict.fromkeys(str(row.get("underlying") or "").upper() for row in batch))
        batch_results.append({
            "batch_number": number,
            "batch_total": len(batches),
            "candidate_count": len(batch),
            "symbols": symbols,
            "summary": result.brief.summary,
            "evidence_refs": refs,
            "risks": batch_risks,
            "uncertainties": batch_uncertainties,
            "provider_cost_inr": float(result.provider_cost_inr),
        })
        candidate_scope += len(batch)
        total_cost += float(result.provider_cost_inr)
        last_budget_snapshot = result.budget_snapshot
        evidence_refs.extend(refs)
        risks.extend(batch_risks)
        uncertainties.extend(batch_uncertainties)
        if progress_callback:
            progress_callback({
                "stage": "AI_CANDIDATE_REVIEW",
                "completed": number,
                "total": len(batches),
                "candidate_scope": candidate_scope,
                "candidate_total": len(candidates),
            })

    analysis_complete = candidate_scope == len(candidates)
    global_summary = None
    global_ranking_complete = False
    global_shortlist_complete = False
    if analysis_complete and len(batches) == 1:
        global_summary = batch_results[0]["summary"]
        global_ranking_complete = True
        global_shortlist_complete = True
    elif analysis_complete and len(batches) > 1:
        if progress_callback:
            progress_callback({
                "stage": "AI_CANDIDATE_SYNTHESIS",
                "completed": 0,
                "total": 1,
                "candidate_scope": candidate_scope,
                "candidate_total": len(candidates),
            })
        synthesis_context = {
            "batch_findings": [{
                "batch_number": item["batch_number"],
                "candidate_count": item["candidate_count"],
                "symbols": item["symbols"],
                "summary": item["summary"][:700],
                "risks": item["risks"][:5],
                "uncertainties": item["uncertainties"][:5],
            } for item in batch_results],
            "strategy_candidates": context_rows(candidates[:batch_size]),
            "candidate_total_evaluated": candidate_scope,
            "instruction": (
                "Synthesize all completed batch reviews and produce a global ranked shortlist "
                "from the strongest supplied deterministic option candidates. State that all "
                "qualified options were reviewed in batches but the global shortlist is limited "
                "to the supplied deterministic leaders. Distinguish option contracts from "
                "underlying-only directional setups. Do not invent Greeks, prices, or trade actions."
            ),
        }
        try:
            synthesis = ai_service.analyze(
                task="COMPARE_RESEARCH_CANDIDATES",
                signals=[],
                estimated_cost_inr=estimated_cost_inr,
                market_context=synthesis_context,
            )
            global_summary = synthesis.brief.summary
            global_shortlist_complete = True
            if progress_callback:
                progress_callback({
                    "stage": "AI_CANDIDATE_SYNTHESIS",
                    "completed": 1,
                    "total": 1,
                    "candidate_scope": candidate_scope,
                    "candidate_total": len(candidates),
                })
            total_cost += float(synthesis.provider_cost_inr)
            last_budget_snapshot = synthesis.budget_snapshot
            evidence_refs.extend(list(synthesis.brief.evidence_refs))
            risks.extend(list(synthesis.brief.risks))
            uncertainties.extend(list(synthesis.brief.uncertainties))
        except Exception as exc:
            ai_error = f"Global synthesis failed: {type(exc).__name__}: {str(exc)[:240]}"

    if global_summary is None:
        global_summary = (
            f"AI reviewed {candidate_scope} of {len(candidates)} qualified option candidates "
            f"in {len(batch_results)} of {len(batches)} batches. A complete global shortlist "
            "is not available; see batch summaries and errors."
        )

    return {
        **scan_result,
        "ai_analysis_performed": candidate_scope > 0,
        "ai_analysis_complete": analysis_complete,
        "ai_global_ranking_complete": global_ranking_complete,
        "ai_global_shortlist_complete": global_shortlist_complete,
        "ai_candidate_scope": candidate_scope,
        "ai_candidate_total": len(candidates),
        "ai_batches_completed": len(batch_results),
        "ai_batches_total": len(batches),
        "ai_batch_summaries": batch_results,
        "ai_summary": global_summary,
        "ai_error": ai_error,
        "ai_evidence_refs": list(dict.fromkeys(evidence_refs)),
        "ai_risks": list(dict.fromkeys(risks)),
        "ai_uncertainties": list(dict.fromkeys(uncertainties)),
        "ai_budget_snapshot": last_budget_snapshot,
        "ai_cost_inr": total_cost,
        "approval_eligible": False,
        "execution_performed": False,
    }


def scan_zerodha_fno_universe(*, horizon="INTRADAY", store=None, progress_callback=None):
    """Production read-only Zerodha adapter."""
    from data.providers.zerodha_provider import ZerodhaMarketDataProvider
    provider = ZerodhaMarketDataProvider()
    selected_store = store or InstrumentStore()

    def candles(symbol, exchange, capability, period, interval):
        return provider.get_historical_candles(symbol, period=period, interval=interval,
                                               exchange=exchange, segment_id=capability)

    def quotes(symbols, capability):
        return provider.get_quote(symbols, exchange="NFO", segment_id=capability)

    return scan_fno_universe(selected_store, horizon=horizon, candle_fetcher=candles,
                             quote_fetcher=quotes, progress_callback=progress_callback)
