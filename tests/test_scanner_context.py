import pytest

import ai_layer.scanner_context as scanner_context_module
from config.capabilities import (
    set_capability_enabled,
    require_capability as real_require_capability,
    CapabilityDisabledError,
)

from ai_layer.scanner_context import (
    build_intraday_research_context,
    build_scanner_research_context,
)


def test_builds_bounded_historical_research_context():
    context = build_scanner_research_context(
        [
            {
                "symbol": "reliance.ns",
                "date": "2026-11-19",
                "close": 1500.25,
                "score": 72,
                "signal": "BULLISH_SETUP",
                "data_source": "Zerodha Kite historical candles",
                "error": None,
                "api_key": "must-not-leak",
            },
            {"symbol": "TCS.NS", "signal": "DATA_ERROR", "error": "provider failed"},
        ],
        scanned_at="2026-11-20T10:00:00+05:30",
    )

    assert context["context_type"] == "HISTORICAL_SCANNER_RESEARCH"
    assert context["scanned_at"] == "2026-11-20T10:00:00+05:30"
    assert context["candidate_count"] == 1
    assert context["excluded_error_count"] == 1
    assert context["candidates"][0]["symbol"] == "RELIANCE.NS"
    assert context["candidates"][0]["score"] == 72
    assert context["data_sources"] == ["Zerodha Kite historical candles"]
    assert "api_key" not in context["candidates"][0]
    assert context["research_only"] is True
    assert context["execution_authority"] is False
    assert context["risk_override_authority"] is False


def test_empty_scanner_context_defaults_to_zerodha_source():
    context = build_scanner_research_context([], scanned_at="2026-11-20T10:00:00+05:30")
    assert context["data_sources"] == ["Zerodha Kite historical candles"]
    assert "historical candle" in context["data_freshness_note"]


def test_rejects_invalid_input_and_candidate_limit():
    with pytest.raises(TypeError):
        build_scanner_research_context("not-a-list")
    with pytest.raises(ValueError):
        build_scanner_research_context([], max_candidates=31)
    with pytest.raises(TypeError):
        build_scanner_research_context([], max_candidates=True)


def test_omits_non_finite_and_unsupported_values():
    context = build_scanner_research_context([{
        "symbol": "INFY",
        "close": float("nan"),
        "score": float("inf"),
        "components": {"trend": {"score": 20}, "bad": object()},
    }])
    candidate = context["candidates"][0]
    assert candidate["close"] is None
    assert candidate["score"] is None
    assert candidate["components"] == {"trend": {"score": 20}}


def test_caps_candidates_and_does_not_treat_scanner_classification_as_trade_direction():
    results = [
        {"symbol": f"STOCK{i}", "signal": "BULLISH_SETUP"}
        for i in range(25)
    ]
    context = build_scanner_research_context(results, max_candidates=10)
    assert context["candidate_count"] == 10
    assert all("direction" not in candidate for candidate in context["candidates"])



def test_intraday_context_marks_data_non_live_and_filters_errors():
    context = build_intraday_research_context([
        {
            "symbol": "RELIANCE.NS",
            "overall": "BULLISH",
            "rank_score": 8,
            "daily_trend": "BULLISH",
            "15m_signal": "BULLISH",
            "5m_signal": "BEARISH",
            "intraday_age_minutes": 45,
            "data_status": "STALE_DURING_MARKET_HOURS",
            "data_is_live": True,
            "data_source": "untrusted source text",
            "api_key": "must-not-leak",
        },
        {"symbol": "TCS.NS", "overall": "DATA_ERROR", "error": "failed"},
    ], scanned_at="2026-11-20T12:00:00+05:30")

    assert context["candidate_count"] == 1
    assert context["excluded_error_count"] == 1
    candidate = context["candidates"][0]
    assert candidate["data_is_live"] is False
    assert candidate["intraday_age_minutes"] == 45
    assert candidate["data_status"] == "STALE_DURING_MARKET_HOURS"
    assert "api_key" not in candidate
    assert context["data_source"] == "Zerodha Kite historical candles"
    assert "historical Zerodha data" in context["data_freshness_note"]
    assert context["research_only"] is True


def test_empty_intraday_context_uses_zerodha_source():
    context = build_intraday_research_context([], scanned_at="2026-11-20T12:00:00+05:30")
    assert context["data_source"] == "Zerodha Kite historical candles"
    assert context["candidate_count"] == 0


def test_intraday_context_validates_input():
    with pytest.raises(TypeError):
        build_intraday_research_context({})
    with pytest.raises(ValueError):
        build_intraday_research_context([], max_candidates=0)



def test_disabled_swing_blocks_scanner_context_for_ai(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.swing", False, db_path=capability_db)
    monkeypatch.setattr(
        scanner_context_module,
        "require_capability",
        lambda capability_id, **kwargs: real_require_capability(
            capability_id, db_path=capability_db
        ),
    )

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        build_scanner_research_context([{"symbol": "INFY", "score": 70}])


def test_disabled_intraday_blocks_intraday_context_for_ai(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=capability_db)
    monkeypatch.setattr(
        scanner_context_module,
        "require_capability",
        lambda capability_id, **kwargs: real_require_capability(
            capability_id, db_path=capability_db
        ),
    )

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        build_intraday_research_context([{"symbol": "INFY", "rank_score": 70}])
