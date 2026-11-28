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


def analyze_opportunities(scan_result: dict, *, ai_service, estimated_cost_inr: float) -> dict:
    """Ask the configured AI service to compare deterministic candidates.

    AI is explanatory only. The deterministic candidate set and scores remain
    unchanged; an AI response cannot promote a candidate into approval or order.
    """
    if not isinstance(scan_result, dict) or scan_result.get("research_only") is not True:
        raise ValueError("A research-only strategy scan result is required.")
    candidates = scan_result.get("candidates", [])
    if not candidates:
        return {**scan_result, "ai_analysis_performed": False, "ai_note": "No qualifying long candidates."}
    signals = [item["signal"] for item in candidates]
    context = {
        "chart_reviews": scan_result.get("chart_reviews", []),
        "strategy_candidates": [{
            "symbol": item["signal"].symbol,
            "strategy_id": item["strategy_id"],
            "strategy_name": item["strategy_name"],
            "horizon": item["signal"].strategy,
            "score": item["signal"].score,
            "entry_reference": item["signal"].entry_price,
            "stop_loss_reference": item["signal"].stop_loss,
            "target_reference": item["signal"].target_1,
            "as_of": item["signal"].as_of,
            "data_source": item["signal"].data_source,
            "rationale": list(item["signal"].rationale),
            "risk_sizing_status": item["risk_sizing_status"],
            "approval_eligible": False,
        } for item in candidates],
        "instruction": (
            "Compare and rank the supplied deterministic candidates from strongest to weakest "
            "using only the supplied evidence. Consider the supplied local OHLCV chart reviews, "
            "market structure, trend, volume and data-quality limitations where available; "
            "do not claim visual-AI interpretation because charts were reviewed locally. "
            "Start the summary with a numbered "
            "ranking naming the exact candidate symbols, then explain each choice "
            "and identify candidates that should be WAIT/AVOID. Do not invent prices, "
            "change deterministic scores, create orders, or claim approval eligibility."
        ),
    }
    result = ai_service.analyze(
        task="COMPARE_RESEARCH_CANDIDATES",
        signals=signals,
        estimated_cost_inr=estimated_cost_inr,
        market_context=context,
    )
    return {
        **scan_result,
        "ai_analysis_performed": True,
        "ai_summary": result.brief.summary,
        "ai_evidence_refs": list(result.brief.evidence_refs),
        "ai_risks": list(result.brief.risks),
        "ai_uncertainties": list(result.brief.uncertainties),
        "ai_budget_snapshot": result.budget_snapshot,
        "ai_cost_inr": result.provider_cost_inr,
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
