from datetime import date
from decimal import Decimal

import numpy as np
import pandas as pd

from instruments.models import (
    AssetClass, Instrument, InstrumentType, Market, OptionType,
)
from instruments.store import InstrumentStore
from scanner.fno_scanner import (
    _quote_timestamp_as_ist, classify_underlying, scan_fno_universe,
)


def candles(base=100.0, slope=0.12, amplitude=0.5):
    i = np.arange(100)
    close = base + i * slope + np.sin(i * 1.7) * amplitude
    return pd.DataFrame({
        "Open": close - 0.1,
        "High": close + 0.3,
        "Low": close - 0.3,
        "Close": close,
        "Volume": np.full(100, 10000),
    }, index=pd.date_range("2026-01-01", periods=100, freq="D"))


def make_contract(kind, *, strike=None, option_type=None, symbol="ABC26DEC110CE"):
    return Instrument(
        instrument_id=f"TEST:{kind}:{symbol}",
        symbol=symbol,
        market=Market.INDIA,
        exchange="NFO",
        segment="STOCK_OPTIONS" if kind == "OPTION" else "STOCK_FUTURES",
        asset_class=AssetClass.EQUITY,
        instrument_type=InstrumentType(kind),
        currency="INR",
        timezone="Asia/Kolkata",
        tick_size=Decimal("0.05"),
        lot_size=25,
        expiry=date(2026, 12, 31),
        strike=Decimal(str(strike)) if strike is not None else None,
        option_type=option_type,
        underlying_symbol="ABC",
        provider_symbol=symbol,
        provider_token="12345",
    )


def test_classify_underlying_returns_bullish_with_atr_levels():
    signal = classify_underlying(candles(slope=0.12))
    assert signal["direction"] == "BULLISH"
    assert signal["option_type"] is OptionType.CALL
    assert signal["underlying_stop"] < signal["close"] < signal["underlying_target"]
    assert 0 < signal["score"] <= 75


def test_flat_market_is_not_forced_into_a_trade():
    frame = candles(slope=0.0, amplitude=0.05)
    signal = classify_underlying(frame)
    assert signal["direction"] == "NEUTRAL"
    assert signal["option_type"] is None
    assert signal["underlying_stop"] is None


def test_full_fno_scan_selects_liquid_atm_option_and_calculates_premium_risk(tmp_path, monkeypatch):
    store = InstrumentStore(tmp_path / "instruments.db")
    option = make_contract(
        "OPTION", strike=110, option_type=OptionType.CALL,
        symbol="ABC26DEC110CE",
    )
    future = make_contract("FUTURE", symbol="ABC26DECFUT")
    store.save_many([option, future])
    # Unit-test scanner calculations independently of production readiness gates.
    import scanner.fno_scanner as fno_module
    monkeypatch.setattr(fno_module, "require_capabilities", lambda *args, **kwargs: None)

    def candle_fetcher(symbol, exchange, capability, period, interval):
        if exchange == "NSE":
            return candles(slope=0.12)
        return candles(base=10, slope=0.012, amplitude=0.05)

    def quote_fetcher(symbols, capability):
        return {
            symbols[0]: {
                "last_price": 10.0,
                "volume": 50000,
                "oi": 250000,
                "depth": {
                    "buy": [{"price": 9.95, "quantity": 1000}],
                    "sell": [{"price": 10.05, "quantity": 1000}],
                },
            }
        }

    result = scan_fno_universe(
        store,
        horizon="SWING",
        candle_fetcher=candle_fetcher,
        quote_fetcher=quote_fetcher,
        today=date(2026, 11, 22),
    )

    assert result["universe_count"] == 1
    assert result["setup_count"] == 1
    assert result["candidate_count"] == 1
    assert result["status_counts"] == {"RESEARCH_CANDIDATE": 1}
    assert result["rejection_examples"] == {}
    candidate = result["results"][0]
    assert candidate["recommendation"] == "BUY CALL"
    assert candidate["contract_symbol"] == "ABC26DEC110CE"
    assert candidate["premium_stop_loss"] < candidate["entry_premium"]
    assert candidate["premium_target"] > candidate["entry_premium"]
    assert candidate["future_contract"].symbol == "ABC26DECFUT"
    # Futures remain metadata/research only while the futures capability is PLANNED.
    assert "future_entry" not in candidate
    assert "future_stop_loss" not in candidate
    assert "future_target" not in candidate
    assert result["research_only"] is True


def test_invalid_horizon_is_rejected(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    try:
        scan_fno_universe(
            store, horizon="WEEKLY", candle_fetcher=lambda *args: None,
            quote_fetcher=lambda *args: {},
        )
    except ValueError as exc:
        assert "INTRADAY or SWING" in str(exc)
    else:
        raise AssertionError("Invalid horizon should be rejected")



def test_quote_timestamp_naive_kite_value_is_normalized_to_ist():
    assert _quote_timestamp_as_ist("2026-11-23 12:04:05") == (
        "2026-11-23T12:04:05+05:30"
    )


def test_quote_timestamp_aware_value_is_converted_to_ist():
    assert _quote_timestamp_as_ist("2026-11-23T06:34:05+00:00") == (
        "2026-11-23T12:04:05+05:30"
    )


def test_quote_timestamp_missing_or_malformed_fails_closed():
    assert _quote_timestamp_as_ist(None) is None
    assert _quote_timestamp_as_ist("not-a-timestamp") is None



def test_ai_reviews_every_qualified_fno_contract_in_batches(monkeypatch):
    from news_intelligence import service as news_service
    from types import SimpleNamespace
    from ai_layer.policy import AIResearchBrief
    from scanner.fno_scanner import analyze_fno_opportunities

    class FakeAI:
        def __init__(self):
            self.calls = []

        def analyze(self, **kwargs):
            context = kwargs["market_context"]
            self.calls.append(context)
            number = len(self.calls)
            summary = "Global option shortlist." if "batch_findings" in context else f"Option batch {number}."
            return SimpleNamespace(
                brief=AIResearchBrief(
                    summary=summary, evidence_refs=(), risks=(), uncertainties=()
                ),
                budget_snapshot={"remaining_inr": 50},
                provider_cost_inr=0.1,
            )

    results = [{
        "underlying": f"STOCK{index:03d}",
        "horizon": "SWING",
        "direction": "BULLISH",
        "score": 70,
        "confidence_score": 70,
        "status": "RESEARCH_CANDIDATE",
        "recommendation": "BUY CALL",
        "contract_symbol": f"STOCK{index:03d}26DEC100CE",
        "expiry": "2026-12-31",
        "strike": 100.0,
        "entry_premium": 10.0,
        "premium_stop_loss": 8.0,
        "premium_target": 14.0,
        "quote_timestamp": "2026-11-29T10:00:00+05:30",
        "premium_candle_timestamp": "2026-11-29T09:55:00+05:30",
        "spread_pct": 1.0,
        "volume": 10000,
        "open_interest": 50000,
        "confidence_type": "rule-based confluence score; not probability",
        "reason": "Trend and momentum aligned",
    } for index in range(51)]
    # A directional setup without a qualified contract must not enter the AI option batches.
    results.append({
        "underlying": "NO_CONTRACT", "horizon": "SWING",
        "direction": "BULLISH", "score": 70, "status": "DIRECTIONAL_SETUP",
    })

    observed_news_symbols = []
    def fake_news_context(symbols):
        observed_news_symbols.append(list(symbols))
        return {"status": "AVAILABLE", "symbols_checked": sorted(set(symbols)), "events": [{"title": "Mapped issuer disclosure", "verification_status": "UNVERIFIED_FEED"}], "research_only": True, "execution_authority": False}
    monkeypatch.setattr(news_service, "build_candidate_news_context", fake_news_context)

    provider = FakeAI()
    result = analyze_fno_opportunities(
        {"research_only": True, "horizon": "SWING", "results": results, "candidate_count": 51},
        ai_service=provider,
        estimated_cost_inr=2.0,
        batch_size=25,
    )
    batch_calls = [item for item in provider.calls if "batch_number" in item]
    synthesis_calls = [item for item in provider.calls if "batch_findings" in item]
    reviewed = [
        row["contract_symbol"]
        for context in batch_calls
        for row in context["strategy_candidates"]
    ]
    assert len(batch_calls) == 3
    assert len(observed_news_symbols) == 3
    assert all(context["news_intelligence"]["status"] == "AVAILABLE" for context in batch_calls)
    assert all("unverified" in context["instruction"].lower() for context in batch_calls)
    assert len(synthesis_calls) == 1
    assert len(reviewed) == 51
    assert len(set(reviewed)) == 51
    assert "NO_CONTRACT" not in str(reviewed)
    assert result["ai_candidate_scope"] == 51
    assert result["ai_candidate_total"] == 51
    assert result["ai_analysis_complete"] is True
    assert result["ai_global_ranking_complete"] is False
    assert result["ai_global_shortlist_complete"] is True
    assert result["execution_performed"] is False


def test_fno_ai_review_stops_safely_when_no_qualified_contract_exists():
    from scanner.fno_scanner import analyze_fno_opportunities

    class NeverCalled:
        def analyze(self, **kwargs):
            raise AssertionError("AI must not be called without qualified option contracts.")

    result = analyze_fno_opportunities(
        {
            "research_only": True,
            "horizon": "INTRADAY",
            "results": [{"underlying": "ABC", "status": "DIRECTIONAL_SETUP"}],
            "candidate_count": 0,
        },
        ai_service=NeverCalled(),
        estimated_cost_inr=2.0,
    )
    assert result["ai_analysis_performed"] is False
    assert result["ai_candidate_total"] == 0
    assert result["execution_performed"] is False
