"""Opt-in recurring NSE cash scan -> Paper approval inbox worker.

The worker creates PENDING proposals only. It never approves proposals,
executes Paper trades, or submits broker orders.
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime, time as clock_time
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
OPEN = clock_time(9, 15)
CLOSE = clock_time(15, 30)


def _inside_session(now):
    return now.weekday() < 5 and OPEN <= now.time().replace(tzinfo=None) <= CLOSE


def _paper_risk_snapshot(*, now, paper_db_path, client=None):
    """Return today's refreshed daily P&L, establishing a safe baseline if absent."""
    from trading_modes.portfolio import get_paper_portfolio
    from paper_trading.daily_pnl_tracker import (
        capture_opening_baseline, update_daily_pnl,
    )
    from brokers.zerodha.client import get_authenticated_client

    portfolio = get_paper_portfolio(paper_db_path)
    if not portfolio.get("available"):
        raise RuntimeError("Paper account is not initialized.")
    daily = portfolio.get("daily_pnl")
    today = now.date().isoformat()
    if not isinstance(daily, dict) or daily.get("trading_day") != today:
        if client is None:
            client = get_authenticated_client()
        capture_opening_baseline(client, now=now, db_path=paper_db_path)
    if client is None:
        client = get_authenticated_client()
    update_daily_pnl(client, now=now, db_path=paper_db_path)
    portfolio = get_paper_portfolio(paper_db_path)
    daily = portfolio.get("daily_pnl")
    if not isinstance(daily, dict) or daily.get("trading_day") != today:
        raise RuntimeError("A current Paper daily P&L snapshot is unavailable.")
    return daily, client


def run_cash_scan_cycle(
    *, now=None, paper_db_path=None, approval_db_path=None,
    capability_db_path=None, scanner_runner=None, proposal_runner=None,
    instrument_loader=None, risk_snapshot_provider=None,
):
    """Run both NSE cash horizons and create only risk-approved PENDING proposals.

    Dependencies are injectable so the full orchestration can be tested without
    Zerodha credentials or network access.
    """
    current = datetime.now(IST) if now is None else now
    if not isinstance(current, datetime) or current.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    current = current.astimezone(IST)
    base = {
        "research_only": True, "approval_required": True,
        "execution_performed": False, "broker_orders_placed": 0,
    }
    if not _inside_session(current):
        return {**base, "status": "OUTSIDE_MARKET_SESSION", "runs": []}

    from trading_modes.runtime_settings import get_operating_mode
    if get_operating_mode() != "SEMI_AUTOMATED":
        return {**base, "status": "SEMI_AUTOMATED_MODE_REQUIRED", "runs": []}

    from paper_trading.ledger import DEFAULT_DB_PATH
    ledger_path = DEFAULT_DB_PATH if paper_db_path is None else paper_db_path
    if risk_snapshot_provider is None:
        daily_pnl, client = _paper_risk_snapshot(
            now=current, paper_db_path=ledger_path,
        )
    else:
        daily_pnl, client = risk_snapshot_provider(
            now=current, paper_db_path=ledger_path,
        )
    if not isinstance(daily_pnl, dict) or daily_pnl.get("trading_day") != current.date().isoformat():
        return {**base, "status": "RISK_SNAPSHOT_UNAVAILABLE", "runs": []}

    if instrument_loader is None:
        from instruments.store import InstrumentStore
        instruments = InstrumentStore().list_instruments(
            market="INDIA", exchange="NSE", segment="CASH", active_only=True,
        )
    else:
        instruments = instrument_loader()
    if not instruments:
        return {**base, "status": "NSE_INSTRUMENT_MASTER_UNAVAILABLE", "runs": []}

    scanner_uses_default = scanner_runner is None
    if scanner_runner is None:
        from scanner.full_market_scan import run_full_nse_horizon_scan
        scanner_runner = run_full_nse_horizon_scan

    # Research AI is advisory. External Gemini use requires an explicit
    # environment consent flag; otherwise use the local Ollama provider.
    ai_service = None
    try:
        import os
        from config.settings import settings
        from ai_layer.budget import DEFAULT_DB_PATH as PROJECT_BUDGET_DB_PATH, ProjectBudget
        from ai_layer.service import AIResearchService
        from ai_layer.ollama_provider import OllamaProvider
        provider = OllamaProvider()
        if (
            os.getenv("GEMINI_API_KEY", "").strip()
            and os.getenv("WEALTHPILOT_ALLOW_EXTERNAL_AI", "").strip().lower() == "true"
        ):
            from ai_layer.gemini_provider import GeminiProvider
            from ai_layer.hybrid_provider import HybridProvider
            provider = HybridProvider(
                gemini=GeminiProvider(model=settings.gemini_model),
                ollama=OllamaProvider(),
            )
        budget = ProjectBudget(
            monthly_budget_inr=settings.project_monthly_budget_inr,
            category_budgets_inr={
                "AI": settings.ai_monthly_budget_inr,
                "MARKET_DATA": 1000,
                "HOSTING": 500,
                "MISC": 500,
            },
            db_path=PROJECT_BUDGET_DB_PATH,
        )
        ai_service = AIResearchService(
            budget, provider=provider, enabled=True, max_output_tokens=900,
            capability_db_path=capability_db_path,
        )
    except Exception:
        # AI availability must never disable deterministic scanning or proposals.
        ai_service = None
    if proposal_runner is None:
        from scanner.opportunity_pipeline import create_proposals_from_scan
        proposal_runner = create_proposals_from_scan

    runs = []
    for horizon in ("INTRADAY", "SWING"):
        try:
            scan_kwargs = {"capability_db_path": capability_db_path}
            if scanner_uses_default:
                scan_kwargs.update({
                    "ai_service": ai_service,
                    "estimated_ai_cost_inr": 0.0,
                })
            scan = scanner_runner(
                instruments, horizon=horizon, **scan_kwargs,
            )
            if scan.get("research_only") is not True or scan.get("execution_performed") is not False:
                raise RuntimeError("Scanner returned an invalid non-research result.")
            proposals = proposal_runner(
                scan,
                preview_context={"daily_pnl": daily_pnl, "now": current},
                approval_db_path=approval_db_path,
                paper_db_path=ledger_path,
                capability_db_path=capability_db_path,
            )
            runs.append({
                "horizon": horizon, "status": "COMPLETED",
                "candidate_count": scan.get("candidate_count", 0),
                "ai_analysis_performed": scan.get("ai_analysis_performed", False),
                "ai_summary": scan.get("ai_summary"),
                "ai_risks": scan.get("ai_risks", []),
                "ai_uncertainties": scan.get("ai_uncertainties", []),
                "ai_error": scan.get("ai_error"),
                "proposals": proposals,
            })
        except Exception as exc:
            runs.append({
                "horizon": horizon, "status": "FAILED",
                "error": f"{type(exc).__name__}: {str(exc)[:300]}",
            })
    return {
        **base,
        "status": "COMPLETED" if all(x["status"] == "COMPLETED" for x in runs) else "PARTIAL",
        "runs": runs,
    }


def run_worker(*, interval_seconds=300, once=False, paper_db_path=None, approval_db_path=None):
    if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int) or not 60 <= interval_seconds <= 1800:
        raise ValueError("Cash scan interval must be between 60 and 1800 seconds.")
    from paper_trading.ledger import DEFAULT_DB_PATH
    from paper_trading.monitor_worker import _ProcessLock
    db_path = DEFAULT_DB_PATH if paper_db_path is None else paper_db_path
    lock_path = Path(db_path).with_suffix(Path(db_path).suffix + ".cash-scan.lock")
    with _ProcessLock(lock_path):
        while True:
            try:
                result = run_cash_scan_cycle(
                    paper_db_path=db_path, approval_db_path=approval_db_path,
                )
                print(
                    f"[{datetime.now(IST).isoformat()}] CASH SCAN {result['status']} "
                    f"runs={len(result['runs'])} "
                    f"ai={sum(1 for item in result['runs'] if item.get('ai_analysis_performed'))}",
                    flush=True,
                )
                for item in result["runs"]:
                    if item.get("ai_summary"):
                        print(
                            f"[{datetime.now(IST).isoformat()}] AI {item['horizon']} RANKING\\n"
                            + str(item["ai_summary"])[:5000],
                            flush=True,
                        )
                    elif item.get("ai_error"):
                        print(
                            f"[{datetime.now(IST).isoformat()}] AI {item['horizon']} UNAVAILABLE: {item['ai_error']}",
                            flush=True,
                        )
            except Exception as exc:
                print(
                    f"[{datetime.now(IST).isoformat()}] CASH SCAN ERROR: "
                    f"{type(exc).__name__}: {str(exc)[:300]}",
                    flush=True,
                )
            if once:
                return
            time.sleep(interval_seconds)


def main():
    parser = argparse.ArgumentParser(description="WealthPilot Paper NSE cash scan worker")
    parser.add_argument("--enable", action="store_true",
                        help="Explicitly enable recurring NSE cash scans and PENDING proposals.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=300)
    args = parser.parse_args()
    if not args.enable:
        parser.error("Cash scan worker is OFF by default; pass --enable explicitly.")
    run_worker(interval_seconds=args.interval, once=args.once)


if __name__ == "__main__":
    main()
