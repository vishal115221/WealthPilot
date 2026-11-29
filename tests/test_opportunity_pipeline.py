import pytest
import numpy as np
import pandas as pd

from ai_layer.policy import AIResearchBrief
from scanner.opportunity_pipeline import analyze_opportunities, scan_candle_batch
from scanner.strategy_preferences import set_strategy_enabled


def candles(rows=100):
    index = pd.date_range("2026-01-01", periods=rows, freq="D", tz="Asia/Kolkata")
    close = np.linspace(100, 150, rows)
    return pd.DataFrame({
        "Open": close - 0.4,
        "High": close + 1.0,
        "Low": close - 1.0,
        "Close": close,
        "Volume": np.full(rows, 100_000.0),
    }, index=index)


def test_scan_uses_enabled_strategies_and_returns_research_candidates(tmp_path):
    strategy_db = tmp_path / "strategies.db"
    capability_db = tmp_path / "capabilities.db"
    for strategy_id in (
        "swing.ma_crossover", "swing.breakout", "swing.pullback",
        "swing.rsi_momentum", "swing.macd_momentum",
        "swing.mean_reversion", "swing.relative_strength",
    ):
        set_strategy_enabled(strategy_id, False, db_path=strategy_db)
    result = scan_candle_batch(
        {"INFY": candles()},
        horizon="SWING",
        data_source="Zerodha Kite historical candles",
        preference_db_path=strategy_db,
        capability_db_path=capability_db,
    )
    assert result["strategies_evaluated"] == 1
    assert result["candidate_count"] == 1
    assert result["candidates"][0]["strategy_id"] == "swing.trend_following"
    assert result["candidates"][0]["signal"].direction == "LONG"
    assert result["approval_eligible"] is False
    assert result["execution_performed"] is False


def test_scan_excludes_short_and_no_trade_from_long_only_contract(tmp_path):
    frame = candles()
    frame["Close"] = np.linspace(150, 100, len(frame))
    frame["Open"] = frame["Close"] + 0.4
    frame["High"] = frame["Close"] + 1.0
    frame["Low"] = frame["Close"] - 1.0
    result = scan_candle_batch(
        {"TCS": frame},
        horizon="SWING",
        data_source="Zerodha Kite historical candles",
        preference_db_path=tmp_path / "strategies.db",
        capability_db_path=tmp_path / "capabilities.db",
    )
    assert all(item["signal"].direction == "LONG" for item in result["candidates"])
    assert result["approval_eligible"] is False


def test_ai_comparison_is_optional_and_cannot_promote_to_approval(tmp_path, monkeypatch):
    from news_intelligence import service as news_service
    expected_news = {"status": "AVAILABLE", "symbols_checked": ["INFY"], "events": [{"title": "INFY contract filing", "verification_status": "UNVERIFIED_FEED"}], "research_only": True, "execution_authority": False}
    monkeypatch.setattr(news_service, "build_candidate_news_context", lambda symbols: expected_news if symbols == ["INFY"] else pytest.fail(f"Unexpected news symbols: {symbols}"))

    class FakeAI:
        def __init__(self):
            self.contexts = []

        def analyze(self, **kwargs):
            self.contexts.append(kwargs["market_context"])
            assert kwargs["task"] == "COMPARE_RESEARCH_CANDIDATES"
            return type("Result", (), {
                "brief": AIResearchBrief(
                    summary="Trend candidate is strongest based on supplied evidence.",
                    evidence_refs=("INFY:swing.trend_following",),
                    risks=("Historical candles are not live prices.",),
                    uncertainties=("No central risk sizing has been performed.",),
                ),
                "budget_snapshot": {"remaining": 10},
                "provider_cost_inr": 0.0,
            })()

    scan = scan_candle_batch(
        {"INFY": candles()},
        horizon="SWING",
        data_source="Zerodha Kite historical candles",
        preference_db_path=tmp_path / "strategies.db",
        capability_db_path=tmp_path / "capabilities.db",
    )
    provider = FakeAI()
    result = analyze_opportunities(scan, ai_service=provider, estimated_cost_inr=0)
    assert provider.contexts[0]["news_intelligence"] == expected_news
    assert "unverified" in provider.contexts[0]["instruction"].lower()
    assert result["ai_analysis_performed"] is True
    assert "strongest" in result["ai_summary"]
    assert result["approval_eligible"] is False
    assert result["execution_performed"] is False


def test_ai_comparison_skips_provider_when_no_candidates():
    result = analyze_opportunities(
        {
            "research_only": True,
            "candidates": [],
            "approval_eligible": False,
            "execution_performed": False,
        },
        ai_service=None,
        estimated_cost_inr=0,
    )
    assert result["ai_analysis_performed"] is False



def test_risk_sized_candidates_create_pending_approval_proposals(tmp_path):
    from scanner.opportunity_pipeline import create_proposals_from_scan
    from paper_trading.ledger import initialize_ledger
    from trading_modes.trade_approval import list_trade_proposals, list_pending_notifications

    paper_db = tmp_path / "paper.db"
    approval_db = tmp_path / "approvals.db"
    initialize_ledger(50_000, db_path=paper_db)
    preview_context = {
        "daily_pnl": {
            "trading_day": "2026-11-20",
            "baseline_at": "2026-11-20T03:45:00+00:00",
            "realized_pnl": 0.0,
            "daily_mark_to_market_pnl": 0.0,
            "updated_at": "2026-11-20T04:59:00+00:00",
        },
        "now": __import__("datetime").datetime.fromisoformat("2026-11-20T10:30:00+05:30"),
    }
    signal = type("Signal", (), {
        "direction": "LONG",
        "research_only": True,
        "strategy": "SWING",
        "symbol": "INFY",
        "score": 84,
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "target_1": 115.0,
        "as_of": "2026-11-20T10:00:00+05:30",
        "rationale": ("Trend confirmation",),
        "risk_flags": (),
    })()
    scan = {
        "research_only": True,
        "horizon": "SWING",
        "data_source": "Zerodha Kite historical candles",
        "candidates": [{"signal": signal, "strategy_id": "swing.trend_following"}],
    }
    result = create_proposals_from_scan(
        scan, preview_context=preview_context,
        approval_db_path=approval_db, paper_db_path=paper_db
    )
    assert result["created_count"] == 1
    assert result["execution_performed"] is False
    assert result["created"][0]["state"] == "PENDING"
    stored = list_trade_proposals(db_path=approval_db)
    assert stored[0]["proposal"]["quantity"] == 50
    assert stored[0]["proposal"]["max_loss_inr"] == 260
    assert len(list_pending_notifications(db_path=approval_db)) == 1


def test_proposal_builder_rejects_non_zerodha_scan(tmp_path):
    from scanner.opportunity_pipeline import create_proposals_from_scan
    from paper_trading.ledger import initialize_ledger

    paper_db = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path=paper_db)
    with pytest.raises(ValueError, match="Zerodha"):
        create_proposals_from_scan({
            "research_only": True,
            "horizon": "SWING",
            "data_source": "Yahoo Finance",
            "candidates": [],
        }, preview_context={
            "daily_pnl": {},
            "now": __import__("datetime").datetime.fromisoformat("2026-11-20T10:30:00+05:30"),
        }, paper_db_path=paper_db)


def test_proposal_builder_skips_candidates_that_cannot_fit_one_share(tmp_path):
    from scanner.opportunity_pipeline import create_proposals_from_scan
    from paper_trading.ledger import initialize_ledger

    paper_db = tmp_path / "paper.db"
    approval_db = tmp_path / "approvals.db"
    initialize_ledger(100, db_path=paper_db)
    preview_context = {
        "daily_pnl": {
            "trading_day": "2026-11-20",
            "baseline_at": "2026-11-20T03:45:00+00:00",
            "realized_pnl": 0.0,
            "daily_mark_to_market_pnl": 0.0,
            "updated_at": "2026-11-20T04:59:00+00:00",
        },
        "now": __import__("datetime").datetime.fromisoformat("2026-11-20T10:30:00+05:30"),
    }
    signal = type("Signal", (), {
        "direction": "LONG", "research_only": True, "strategy": "SWING",
        "symbol": "EXPENSIVE", "score": 80, "entry_price": 500.0,
        "stop_loss": 490.0, "target_1": 520.0,
        "as_of": "2026-11-20T10:00:00+05:30",
        "rationale": ("Trend confirmation",), "risk_flags": (),
    })()
    result = create_proposals_from_scan({
        "research_only": True, "horizon": "SWING",
        "data_source": "Zerodha Kite historical candles",
        "candidates": [{"signal": signal, "strategy_id": "swing.trend_following"}],
    }, preview_context=preview_context,
       approval_db_path=approval_db, paper_db_path=paper_db)
    assert result["created_count"] == 0
    assert result["skipped"][0]["symbol"] == "EXPENSIVE"


def test_central_paper_kill_switch_blocks_proposal_creation(tmp_path):
    from datetime import datetime
    from scanner.opportunity_pipeline import create_proposals_from_scan
    from paper_trading.ledger import initialize_ledger, set_paper_kill_switch
    from trading_modes.trade_approval import list_trade_proposals

    paper_db = tmp_path / "paper.db"
    approval_db = tmp_path / "approvals.db"
    initialize_ledger(50_000, db_path=paper_db)
    set_paper_kill_switch(True, reason="test halt", db_path=paper_db)
    signal = type("Signal", (), {
        "direction": "LONG", "research_only": True, "strategy": "SWING",
        "symbol": "INFY", "score": 84, "entry_price": 100.0,
        "stop_loss": 95.0, "target_1": 115.0,
        "as_of": "2026-11-20T10:00:00+05:30",
        "rationale": ("Trend confirmation",), "risk_flags": (),
    })()
    result = create_proposals_from_scan({
        "research_only": True, "horizon": "SWING",
        "data_source": "Zerodha Kite historical candles",
        "candidates": [{"signal": signal, "strategy_id": "swing.trend_following"}],
    }, preview_context={
        "daily_pnl": {
            "trading_day": "2026-11-20",
            "baseline_at": "2026-11-20T03:45:00+00:00",
            "realized_pnl": 0.0,
            "daily_mark_to_market_pnl": 0.0,
            "updated_at": "2026-11-20T04:59:00+00:00",
        },
        "now": datetime.fromisoformat("2026-11-20T10:30:00+05:30"),
    }, approval_db_path=approval_db, paper_db_path=paper_db)

    assert result["created_count"] == 0
    assert result["skipped"][0]["preview_status"] == "BLOCKED"
    assert "kill switch" in result["skipped"][0]["reason"].lower()
    assert list_trade_proposals(db_path=approval_db) == []


def test_persisted_full_market_scan_signal_dict_creates_pending_proposal(tmp_path):
    """A scan job JSON round-trip must not break the approval-inbox handoff."""
    from datetime import datetime
    from scanner.opportunity_pipeline import create_proposals_from_scan
    from paper_trading.ledger import initialize_ledger
    from trading_modes.trade_approval import list_trade_proposals

    paper_db = tmp_path / "paper.db"
    approval_db = tmp_path / "approvals.db"
    initialize_ledger(50_000, db_path=paper_db)
    scan = {
        "research_only": True,
        "horizon": "SWING",
        "data_source": "Zerodha Kite historical candles",
        "candidates": [{
            "strategy_id": "swing.trend_following",
            "signal": {
                "symbol": "INFY", "strategy": "SWING", "direction": "LONG",
                "score": 84, "as_of": "2026-11-20T10:00:00+05:30",
                "data_source": "Zerodha Kite historical candles",
                "entry_price": 100.0, "stop_loss": 95.0, "target_1": 115.0,
                "target_2": None, "rationale": ["Trend confirmation"],
                "risk_flags": [], "research_only": True,
            },
        }],
    }
    result = create_proposals_from_scan(
        scan,
        preview_context={
            "daily_pnl": {
                "trading_day": "2026-11-20",
                "baseline_at": "2026-11-20T03:45:00+00:00",
                "realized_pnl": 0.0,
                "daily_mark_to_market_pnl": 0.0,
                "updated_at": "2026-11-20T04:59:00+00:00",
            },
            "now": datetime.fromisoformat("2026-11-20T10:30:00+05:30"),
        },
        approval_db_path=approval_db,
        paper_db_path=paper_db,
    )

    assert result["created_count"] == 1
    assert result["created"][0]["state"] == "PENDING"
    assert result["execution_performed"] is False
    assert list_trade_proposals(db_path=approval_db)[0]["proposal"]["symbol"] == "INFY"



def test_ai_comparison_reviews_all_candidates_in_batches_and_synthesizes_global_leaders():
    from types import SimpleNamespace

    class BatchAI:
        def __init__(self):
            self.calls = []

        def analyze(self, **kwargs):
            context = kwargs["market_context"]
            self.calls.append(context)
            number = len(self.calls)
            summary = (
                "Global synthesis ranks the strongest deterministic candidates."
                if context.get("batch_findings")
                else f"Batch {number} ranked its candidates."
            )
            return SimpleNamespace(
                brief=AIResearchBrief(
                    summary=summary,
                    evidence_refs=(f"batch-{number}",),
                    risks=(f"risk-{number}",),
                    uncertainties=(f"uncertainty-{number}",),
                ),
                budget_snapshot={"remaining_inr": 100},
                provider_cost_inr=0.25,
            )

    candidates = []
    for index in range(51):
        signal = SimpleNamespace(
            symbol=f"S{index:03d}",
            strategy="SWING",
            score=100 - index,
            entry_price=100.0,
            stop_loss=95.0,
            target_1=110.0,
            as_of="2026-11-29T10:00:00+05:30",
            data_source="Zerodha Kite historical candles",
            rationale=("Deterministic test signal",),
        )
        candidates.append({
            "signal": signal,
            "strategy_id": "swing.trend_following",
            "strategy_name": "Trend Following",
            "risk_sizing_status": "NOT_SIZED",
        })

    provider = BatchAI()
    result = analyze_opportunities(
        {"research_only": True, "candidates": candidates},
        ai_service=provider,
        estimated_cost_inr=2.0,
        batch_size=25,
    )

    batch_contexts = [item for item in provider.calls if "batch_number" in item]
    synthesis_contexts = [item for item in provider.calls if "batch_findings" in item]
    reviewed_symbols = [
        row["symbol"]
        for context in batch_contexts
        for row in context["strategy_candidates"]
    ]
    assert len(batch_contexts) == 3
    assert len(synthesis_contexts) == 1
    assert len(reviewed_symbols) == 51
    assert len(set(reviewed_symbols)) == 51
    assert result["ai_candidate_scope"] == 51
    assert result["ai_candidate_total"] == 51
    assert result["ai_batches_completed"] == 3
    assert result["ai_batches_total"] == 3
    assert result["ai_analysis_complete"] is True
    assert result["ai_global_ranking_complete"] is False
    assert result["ai_global_shortlist_complete"] is True
    assert result["ai_summary"].startswith("Global synthesis")
    assert result["ai_cost_inr"] == 1.0
    assert result["approval_eligible"] is False
    assert result["execution_performed"] is False


def test_ai_batch_failure_reports_partial_candidate_coverage_without_approval():
    from types import SimpleNamespace

    class FailingBatchAI:
        def __init__(self):
            self.calls = 0

        def analyze(self, **kwargs):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("budget exhausted")
            return SimpleNamespace(
                brief=AIResearchBrief(
                    summary="First batch reviewed.",
                    evidence_refs=(),
                    risks=(),
                    uncertainties=(),
                ),
                budget_snapshot={"remaining_inr": 1},
                provider_cost_inr=0.5,
            )

    candidates = []
    for index in range(30):
        signal = SimpleNamespace(
            symbol=f"T{index:03d}", strategy="SWING", score=90-index,
            entry_price=100.0, stop_loss=95.0, target_1=110.0,
            as_of="2026-11-29T10:00:00+05:30",
            data_source="Zerodha Kite historical candles",
            rationale=("Test signal",),
        )
        candidates.append({
            "signal": signal,
            "strategy_id": "swing.trend_following",
            "strategy_name": "Trend Following",
            "risk_sizing_status": "NOT_SIZED",
        })

    provider = FailingBatchAI()
    result = analyze_opportunities(
        {"research_only": True, "candidates": candidates},
        ai_service=provider,
        estimated_cost_inr=2.0,
        batch_size=25,
    )
    assert result["ai_candidate_scope"] == 25
    assert result["ai_candidate_total"] == 30
    assert result["ai_analysis_complete"] is False
    assert result["ai_global_ranking_complete"] is False
    assert result["ai_batches_completed"] == 1
    assert "budget exhausted" in result["ai_error"]
    assert result["approval_eligible"] is False
    assert result["execution_performed"] is False
