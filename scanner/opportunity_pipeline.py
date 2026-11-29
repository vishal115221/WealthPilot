"""Strategy-to-AI research pipeline for supplied NSE cash candle batches.

Deterministic strategies create candidate signals. The optional AI service can
compare and explain them, but cannot size, approve, or execute trades. Candidates
are not sent to the approval inbox until central risk sizing is implemented.
"""
from __future__ import annotations

from scanner.strategy_engine import evaluate_enabled_strategies
from scanner.strategy_contract import StrategySignal


def scan_candle_batch(
    symbol_frames: dict,
    *,
    horizon: str,
    data_source: str,
    preference_db_path=None,
    capability_db_path=None,
    all_strategies=False,
) -> dict:
    """Evaluate enabled strategies, or the complete strategy library, per symbol."""
    if not isinstance(symbol_frames, dict) or not symbol_frames:
        raise ValueError("symbol_frames must be a non-empty symbol-to-DataFrame mapping.")
    candidates = []
    errors = []
    evaluated_count = 0
    for symbol, frame in symbol_frames.items():
        try:
            if all_strategies:
                from scanner.strategy_engine import list_strategies
                selected_ids = [item["strategy_id"] for item in list_strategies(horizon)]
                results = evaluate_enabled_strategies(
                    frame, symbol=symbol, data_source=data_source,
                    horizon=horizon, enabled_strategy_ids=selected_ids,
                )
            else:
                results = evaluate_enabled_strategies(
                    frame, symbol=symbol, data_source=data_source, horizon=horizon,
                    preference_db_path=preference_db_path,
                    capability_db_path=capability_db_path,
                )
            evaluated_count += sum(
                1 for result in results
                if result.get("evaluation_status") != "DATA_UNAVAILABLE"
            )
            for result in results:
                if result.get("evaluation_status") == "DATA_UNAVAILABLE":
                    errors.append({
                        "symbol": str(symbol),
                        "strategy_id": result["strategy_id"],
                        "error": result["error"],
                    })
                    continue
                if result["direction"] != "LONG":
                    continue
                signal = StrategySignal(
                    symbol=result["symbol"],
                    strategy=result["horizon"],
                    direction="LONG",
                    timeframe="1d" if result["horizon"] == "SWING" else "intraday",
                    score=result["score"],
                    score_coverage=100,
                    as_of=result["as_of"],
                    data_source=result["data_source"],
                    entry_price=result["entry_reference"],
                    stop_loss=result["stop_loss_reference"],
                    target_1=result["target_reference"],
                    rationale=tuple(result["rationale"]),
                    risk_flags=(),
                    research_only=True,
                )
                candidates.append({
                    "signal": signal,
                    "strategy_id": result["strategy_id"],
                    "strategy_name": result["strategy_name"],
                    "risk_sizing_status": result["risk_sizing_status"],
                    "approval_eligible": False,
                })
        except Exception as exc:
            errors.append({"symbol": str(symbol), "error": str(exc)})

    candidates.sort(
        key=lambda item: (item["signal"].score, item["strategy_id"], item["signal"].symbol),
        reverse=True,
    )
    return {
        "horizon": horizon.strip().upper(),
        "data_source": data_source,
        "symbols_received": len(symbol_frames),
        "strategies_evaluated": evaluated_count,
        "candidate_count": len(candidates),
        "candidates": candidates,
        "errors": errors,
        "research_only": True,
        "ai_analysis_performed": False,
        "approval_eligible": False,
        "execution_performed": False,
    }



def _create_proposals_from_scan_unlocked(
    scan_result: dict,
    *,
    preview_context: dict,
    approval_db_path=None,
    paper_db_path=None,
    capability_db_path=None,
) -> dict:
    """Create inbox proposals only after the central Paper risk preview passes.

    preview_context must contain a current daily P&L snapshot and timezone-aware
    now value. This function never approves or executes a proposal.
    """
    from config.capabilities import require_capability
    from paper_trading.ledger import DEFAULT_DB_PATH, get_account, get_paper_kill_switch, _connect
    from paper_trading.execution import get_paper_positions
    from paper_trading.derivative_ledger import get_derivative_positions
    from paper_trading.trade_preview import build_paper_trade_preview
    from trading_modes.trade_approval import TradeProposal, create_trade_proposal

    if not isinstance(scan_result, dict) or scan_result.get("research_only") is not True:
        raise ValueError("A research-only strategy scan result is required.")
    if not isinstance(preview_context, dict):
        raise ValueError("A complete central Paper preview_context is required.")
    required_context = {"daily_pnl", "now"}
    missing_context = sorted(required_context - set(preview_context))
    if missing_context:
        raise ValueError(
            "preview_context is missing required fields: " + ", ".join(missing_context)
        )

    horizon = str(scan_result.get("horizon", "")).strip().upper()
    if horizon not in {"SWING", "INTRADAY"}:
        raise ValueError("Only SWING and INTRADAY NSE cash proposals are supported.")
    data_source = scan_result.get("data_source")
    if not isinstance(data_source, str) or "zerodha" not in data_source.lower():
        raise ValueError("Only explicitly identified Zerodha market data may create proposals.")

    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capability("trading.paper", **capability_kwargs)
    require_capability("segment.nse_cash", **capability_kwargs)
    require_capability("strategy.swing" if horizon == "SWING" else "strategy.intraday", **capability_kwargs)

    ledger_path = DEFAULT_DB_PATH if paper_db_path is None else paper_db_path
    account = get_account(ledger_path)
    if account is None:
        raise RuntimeError("Paper account is not initialized. Initialize the Paper ledger before sizing proposals.")
    positions = get_paper_positions(ledger_path)
    with _connect(ledger_path) as connection:
        derivative_schema = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='paper_derivative_positions'"
        ).fetchone()
    derivative_positions = (
        get_derivative_positions(ledger_path) if derivative_schema else []
    )
    safety = get_paper_kill_switch(ledger_path)

    created = []
    skipped = []
    previewed = 0
    for candidate in scan_result.get("candidates", []):
        signal = candidate.get("signal") if isinstance(candidate, dict) else None
        strategy_id = candidate.get("strategy_id") if isinstance(candidate, dict) else None
        if signal is None or not strategy_id:
            skipped.append({"reason": "Candidate is missing its signal or strategy identifier."})
            continue
        # Full-market scan jobs persist JSON results between Streamlit reruns.
        # Their StrategySignal objects therefore arrive here as dictionaries,
        # while in-process watchlist scans may still supply dataclass objects.
        # Read both representations through one strict accessor; never infer
        # missing safety fields or promote an unmarked signal.
        def signal_value(name, default=None):
            return signal.get(name, default) if isinstance(signal, dict) else getattr(signal, name, default)

        symbol = str(signal_value("symbol", "")).strip().upper().removesuffix(".NS")
        if signal_value("direction") != "LONG" or signal_value("research_only") is not True:
            skipped.append({"symbol": symbol or "UNKNOWN", "reason": "Only research-only LONG signals are supported."})
            continue
        if signal_value("strategy") != horizon:
            skipped.append({"symbol": symbol, "reason": "Candidate horizon does not match scan horizon."})
            continue

        # Match the execution service's proposal-age policy so stale research
        # never fills the approval inbox in the first place.
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        try:
            signal_time = datetime.fromisoformat(str(signal_value("as_of")))
            if signal_time.tzinfo is None:
                if horizon == "INTRADAY":
                    raise ValueError("Intraday scanner timestamp must include a timezone.")
                signal_time = signal_time.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
            current_time = preview_context["now"]
            if not isinstance(current_time, datetime) or current_time.tzinfo is None:
                raise ValueError("Preview time must include a timezone.")
            age_seconds = (
                current_time.astimezone(timezone.utc)
                - signal_time.astimezone(timezone.utc)
            ).total_seconds()
            maximum_age = 20 * 60 if horizon == "INTRADAY" else 5 * 24 * 60 * 60
            if age_seconds < -300 or age_seconds > maximum_age:
                raise ValueError("Scanner candidate data is stale or future-dated.")
        except (AttributeError, TypeError, ValueError) as exc:
            skipped.append({
                "symbol": symbol,
                "strategy_id": strategy_id,
                "reason": str(exc) or "Scanner candidate timestamp is invalid.",
                "preview_status": "BLOCKED",
            })
            continue

        entry = signal_value("entry_price")
        stop = signal_value("stop_loss")
        target = signal_value("target_1")
        target_2 = signal_value("target_2")
        if entry is None or stop is None or target is None or not (0 < stop < entry < target):
            skipped.append({"symbol": symbol, "reason": "Valid entry, stop and target references are required."})
            continue

        setup = {
            "setup_status": "ELIGIBLE_FOR_PAPER_RISK_REVIEW",
            "entry_reference": entry,
            "stop_loss": stop,
            "target_1": target,
            "target_2": target_2,
            "research_only": True,
        }
        preview = build_paper_trade_preview(
            setup,
            symbol=symbol,
            account=account,
            positions=positions,
            derivative_positions=derivative_positions,
            daily_pnl=preview_context["daily_pnl"],
            safety=safety,
            now=preview_context["now"],
            strategy=horizon,
            capability_db_path=capability_db_path,
        )
        previewed += 1
        if preview.get("preview_status") != "READY_FOR_EXPLICIT_PAPER_APPROVAL":
            skipped.append({
                "symbol": symbol,
                "strategy_id": strategy_id,
                "reason": preview.get("reason") or "Central Paper risk preview blocked this candidate.",
                "preview_status": preview.get("preview_status", "BLOCKED"),
            })
            continue

        proposal = TradeProposal(
            symbol=symbol,
            strategy_id=str(strategy_id),
            market="NSE",
            instrument_type="CASH",
            horizon=horizon,
            direction="LONG",
            score=int(signal_value("score")),
            entry=float(preview["entry_price"]),
            stop_loss=float(preview["stop_loss"]),
            target=float(preview["target_1"]),
            quantity=int(preview["quantity"]),
            max_loss_inr=float(preview["estimated_total_risk"]),
            data_source=data_source,
            data_as_of=str(signal_value("as_of")),
            rationale=tuple(signal_value("rationale", ()) or ()),
            risk_flags=tuple(signal_value("risk_flags", ()) or ()),
        )
        kwargs = {} if approval_db_path is None else {"db_path": approval_db_path}
        result = create_trade_proposal(proposal, **kwargs)
        if result["state"] not in {"PENDING", "APPROVED"}:
            skipped.append({
                "symbol": symbol, "strategy_id": strategy_id,
                "reason": "Existing proposal is terminal (" + str(result["state"]) + "); no reservation created.",
                "preview_status": "BLOCKED",
            })
            continue
        from paper_trading.capital_reservations import reserve_proposal_capital
        try:
            reserve_proposal_capital(
                result["proposal_id"], "CASH",
                float(proposal.entry) * int(proposal.quantity) * 1.001,
                db_path=ledger_path,
            )
        except Exception as exc:
            from trading_modes.trade_approval import fail_unreserved_trade_proposal
            fail_unreserved_trade_proposal(
                result["proposal_id"], str(exc),
                **kwargs,
            )
            skipped.append({
                "symbol": symbol,
                "strategy_id": strategy_id,
                "reason": "Capital reservation failed; proposal was rejected: " + str(exc),
                "preview_status": "BLOCKED",
            })
            continue
        created.append(result)

    return {
        "created_count": len(created),
        "created": created,
        "skipped": skipped,
        "previewed_count": previewed,
        "sizing_capital_inr": float(account["available_cash"]),
        "research_only": True,
        "execution_performed": False,
        "note": "Every created proposal passed the central Paper risk preview. Fresh quote, risk, daily-loss, portfolio, capability and kill-switch checks run again before Paper execution.",
    }


def create_proposals_from_scan(
    scan_result: dict,
    *,
    preview_context: dict,
    approval_db_path=None,
    paper_db_path=None,
    capability_db_path=None,
) -> dict:
    """Serialize cash proposal sizing and persistence with the F&O scanner.

    Both segments consume one Paper account, so both pipelines acquire the
    same lease in the shared Paper ledger before sizing or writing proposals.
    """
    from paper_trading.ledger import DEFAULT_DB_PATH
    from trading_modes.derivative_trade_approval import derivative_proposal_pipeline_lock

    ledger_path = DEFAULT_DB_PATH if paper_db_path is None else paper_db_path
    with derivative_proposal_pipeline_lock(ledger_path, lease_seconds=1800):
        return _create_proposals_from_scan_unlocked(
            scan_result,
            preview_context=preview_context,
            approval_db_path=approval_db_path,
            paper_db_path=ledger_path,
            capability_db_path=capability_db_path,
        )


def analyze_opportunities(
    scan_result: dict,
    *,
    ai_service,
    estimated_cost_inr: float,
    batch_size: int = 25,
    progress_callback=None,
) -> dict:
    """Evaluate every deterministic candidate in bounded AI batches.

    Each batch is compared independently. For multi-batch scans, a final
    synthesis compares the batch findings and the strongest deterministic
    candidates. AI never changes scanner scores or grants approval authority.
    estimated_cost_inr is the budget reservation per provider call.
    """
    if not isinstance(scan_result, dict) or scan_result.get("research_only") is not True:
        raise ValueError("A research-only strategy scan result is required.")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= 50:
        raise ValueError("batch_size must be an integer between 1 and 50.")
    candidates = scan_result.get("candidates", [])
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
            "ai_note": "No qualifying long candidates.",
            "approval_eligible": False,
            "execution_performed": False,
        }

    def signal_value(signal, name, default=None):
        return signal.get(name, default) if isinstance(signal, dict) else getattr(signal, name, default)

    def candidate_context(items):
        rows = []
        for item in items:
            signal = item.get("signal") if isinstance(item, dict) else None
            if signal is None:
                continue
            rows.append({
                "symbol": signal_value(signal, "symbol"),
                "strategy_id": item.get("strategy_id"),
                "strategy_name": item.get("strategy_name"),
                "horizon": signal_value(signal, "strategy"),
                "score": signal_value(signal, "score"),
                "entry_reference": signal_value(signal, "entry_price"),
                "stop_loss_reference": signal_value(signal, "stop_loss"),
                "target_reference": signal_value(signal, "target_1"),
                "as_of": signal_value(signal, "as_of"),
                "data_source": signal_value(signal, "data_source"),
                "rationale": list(signal_value(signal, "rationale", ()) or ()),
                "risk_sizing_status": item.get("risk_sizing_status"),
                "approval_eligible": False,
            })
        return rows

    batches = [
        candidates[index:index + batch_size]
        for index in range(0, len(candidates), batch_size)
    ]
    batch_results = []
    evidence_refs = []
    risks = []
    uncertainties = []
    total_cost = 0.0
    last_budget_snapshot = None
    ai_error = None
    candidate_scope = 0

    for batch_number, batch in enumerate(batches, start=1):
        if progress_callback:
            progress_callback({
                "stage": "AI_CANDIDATE_REVIEW",
                "completed": batch_number - 1,
                "total": len(batches),
                "candidate_scope": candidate_scope,
                "candidate_total": len(candidates),
            })
        signals = [item["signal"] for item in batch]
        try:
            from news_intelligence.service import build_candidate_news_context
            batch_symbols = [
                str(signal_value(item.get("signal"), "symbol", "")).upper()
                for item in batch if item.get("signal") is not None
            ]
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
            "chart_reviews": scan_result.get("chart_reviews", []),
            "batch_number": batch_number,
            "batch_total": len(batches),
            "candidate_batch_size": len(batch),
            "candidate_total": len(candidates),
            "strategy_candidates": candidate_context(batch),
            "instruction": (
                "Compare and rank every candidate in this batch from strongest to weakest "
                "using only supplied evidence. This is one batch of a larger scan; do not "
                "claim this is the global ranking. Consider local OHLCV chart reviews, "
                "market structure, trend, volume and data-quality limitations where available. "
                "Use exact-symbol news_intelligence as a cautious evidence overlay. Surface relevant unverified, negative or mixed events; never treat headlines as confirmed or assume they are not priced in. "
                "Start with a numbered ranking naming exact symbols and strategy IDs, then "
                "explain WAIT/AVOID candidates. Do not invent prices, change deterministic "
                "scores, create orders or claim approval eligibility."
            ),
        }
        try:
            result = ai_service.analyze(
                task="COMPARE_RESEARCH_CANDIDATES",
                signals=signals,
                estimated_cost_inr=estimated_cost_inr,
                market_context=context,
            )
        except Exception as exc:
            ai_error = f"Batch {batch_number}/{len(batches)} failed: {type(exc).__name__}: {str(exc)[:240]}"
            break

        summary = result.brief.summary
        refs = list(result.brief.evidence_refs)
        batch_risks = list(result.brief.risks)
        batch_uncertainties = list(result.brief.uncertainties)
        symbols = list(dict.fromkeys(
            str(signal_value(item.get("signal"), "symbol", "")).upper()
            for item in batch if item.get("signal") is not None
        ))
        batch_results.append({
            "batch_number": batch_number,
            "batch_total": len(batches),
            "candidate_count": len(batch),
            "symbols": symbols,
            "summary": summary,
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
                "completed": batch_number,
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
        # AI has now evaluated every candidate. Synthesize the batch findings
        # against the strongest deterministic candidates for a global shortlist.
        strongest = candidates[:batch_size]
        synthesis_context = {
            "batch_findings": [{
                "batch_number": item["batch_number"],
                "candidate_count": item["candidate_count"],
                "symbols": item["symbols"],
                "summary": item["summary"][:700],
                "risks": item["risks"][:5],
                "uncertainties": item["uncertainties"][:5],
            } for item in batch_results],
            "strategy_candidates": candidate_context(strongest),
            "candidate_total_evaluated": candidate_scope,
            "instruction": (
                "Synthesize the completed AI reviews of all candidate batches. "
                "Produce a global ranked shortlist from the supplied strongest deterministic "
                "candidates, using the batch findings as additional context. State that every "
                "candidate was reviewed in batches, but the global shortlist is limited to the "
                "supplied deterministic leaders. Explain disagreements and WAIT/AVOID cases. "
                "Do not invent prices, modify deterministic scores, approve or execute trades."
            ),
        }
        try:
            synthesis = ai_service.analyze(
                task="COMPARE_RESEARCH_CANDIDATES",
                signals=[item["signal"] for item in strongest],
                estimated_cost_inr=estimated_cost_inr,
                market_context=synthesis_context,
            )
            global_summary = synthesis.brief.summary
            # The synthesis globally ranks the strongest deterministic shortlist,
            # not every candidate pairwise across the entire universe.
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
            f"AI reviewed {candidate_scope} of {len(candidates)} candidates in "
            f"{len(batch_results)} of {len(batches)} batches. "
            "A complete global ranking is not available; see batch summaries and errors."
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



def add_intraday_strategy_features(frame):
    """Derive session VWAP, first-15-minute opening range and prior-day levels."""
    import pandas as pd

    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("Intraday candles must be a non-empty DataFrame.")
    required = {"High", "Low", "Close", "Volume"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError("Intraday candles missing columns: " + ", ".join(sorted(missing)))
    result = frame.copy()
    if not result.index.is_monotonic_increasing or result.index.has_duplicates:
        raise ValueError("Intraday candle index must be strictly increasing and unique.")
    if getattr(result.index, "tz", None) is not None:
        session_dates = pd.Index(result.index.tz_convert("Asia/Kolkata").date)
    else:
        session_dates = pd.Index(result.index.date)
    typical = (result["High"] + result["Low"] + result["Close"]) / 3.0
    volume = pd.to_numeric(result["Volume"], errors="coerce").fillna(0)
    cumulative_pv = (typical * volume).groupby(session_dates).cumsum()
    cumulative_volume = volume.groupby(session_dates).cumsum()
    result["VWAP"] = cumulative_pv / cumulative_volume.replace(0, float("nan"))

    session_groups = result.groupby(session_dates, sort=True)
    opening_high = {}
    opening_low = {}
    daily_high = {}
    daily_low = {}
    for day, group in session_groups:
        opening = group.iloc[:3]
        opening_high[day] = float(opening["High"].max())
        opening_low[day] = float(opening["Low"].min())
        daily_high[day] = float(group["High"].max())
        daily_low[day] = float(group["Low"].min())
    unique_days = list(daily_high)
    previous_levels = {}
    for index, day in enumerate(unique_days):
        if index:
            previous_day = unique_days[index - 1]
            previous_levels[day] = (daily_high[previous_day], daily_low[previous_day])
    result["OpeningRangeHigh"] = [opening_high[day] for day in session_dates]
    result["OpeningRangeLow"] = [opening_low[day] for day in session_dates]
    result["PriorDayHigh"] = [
        previous_levels.get(day, (float("nan"), float("nan")))[0]
        for day in session_dates
    ]
    result["PriorDayLow"] = [
        previous_levels.get(day, (float("nan"), float("nan")))[1]
        for day in session_dates
    ]
    return result


def scan_zerodha_strategy_universe(
    symbols,
    *,
    horizon,
    candle_fetcher=None,
    ai_service=None,
    estimated_ai_cost_inr=0.0,
    preference_db_path=None,
    capability_db_path=None,
    max_symbols=25,
):
    """Fetch Zerodha OHLCV for a bounded NSE universe, evaluate enabled rules,
    and optionally request an AI comparison of deterministic long candidates.
    """
    from config.capabilities import require_capability
    from data.providers.zerodha_provider import ZerodhaMarketDataProvider

    selected_horizon = horizon.strip().upper() if isinstance(horizon, str) else ""
    if selected_horizon not in {"SWING", "INTRADAY"}:
        raise ValueError("horizon must be SWING or INTRADAY.")
    if isinstance(max_symbols, bool) or not isinstance(max_symbols, int) or not 1 <= max_symbols <= 100:
        raise ValueError("max_symbols must be an integer between 1 and 100.")
    capability_id = "strategy.swing" if selected_horizon == "SWING" else "strategy.intraday"
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capability(capability_id, **capability_kwargs)
    require_capability("segment.nse_cash", **capability_kwargs)

    cleaned = list(dict.fromkeys(
        str(symbol).strip().upper().removesuffix(".NS")
        for symbol in symbols if str(symbol).strip()
    ))
    if not cleaned:
        raise ValueError("Provide at least one NSE symbol.")
    if len(cleaned) > max_symbols:
        raise ValueError(f"Universe is limited to {max_symbols} symbols per run.")

    provider = None
    if candle_fetcher is None:
        provider = ZerodhaMarketDataProvider()
        candle_fetcher = lambda symbol, period, interval: provider.get_historical_candles(
            symbol, period=period, interval=interval, exchange="NSE"
        )

    frames = {}
    fetch_errors = []
    period, interval = ("6mo", "1d") if selected_horizon == "SWING" else ("5d", "5m")
    for symbol in cleaned:
        try:
            frame = candle_fetcher(symbol, period, interval)
            if selected_horizon == "INTRADAY":
                frame = add_intraday_strategy_features(frame)
            frames[symbol] = frame
        except Exception as exc:
            fetch_errors.append({"symbol": symbol, "error": str(exc)})

    if not frames:
        return {
            "horizon": selected_horizon, "data_source": "Zerodha Kite historical candles",
            "symbols_received": len(cleaned), "strategies_evaluated": 0,
            "candidate_count": 0, "candidates": [], "errors": fetch_errors,
            "research_only": True, "ai_analysis_performed": False,
            "approval_eligible": False, "execution_performed": False,
        }

    result = scan_candle_batch(
        frames,
        horizon=selected_horizon,
        data_source="Zerodha Kite historical candles",
        preference_db_path=preference_db_path,
        capability_db_path=capability_db_path,
    )
    result["symbols_received"] = len(cleaned)
    result["symbols_fetched"] = len(frames)
    result["errors"] = fetch_errors + result["errors"]
    if ai_service is not None and result["candidate_count"]:
        result = analyze_opportunities(
            result, ai_service=ai_service,
            estimated_cost_inr=estimated_ai_cost_inr,
        )
    return result
