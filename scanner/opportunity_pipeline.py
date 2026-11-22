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
) -> dict:
    """Evaluate all enabled strategies for each symbol's completed OHLCV frame."""
    if not isinstance(symbol_frames, dict) or not symbol_frames:
        raise ValueError("symbol_frames must be a non-empty symbol-to-DataFrame mapping.")
    candidates = []
    errors = []
    evaluated_count = 0
    for symbol, frame in symbol_frames.items():
        try:
            results = evaluate_enabled_strategies(
                frame,
                symbol=symbol,
                data_source=data_source,
                horizon=horizon,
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
            "Compare and explain the supplied deterministic candidates. Do not "
            "invent prices, change scores, create orders, or claim approval eligibility."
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
