from types import SimpleNamespace

import numpy as np
import pandas as pd

import scanner.full_market_scan as full_scan


def _instrument(symbol, *, active=True, exchange="NSE", segment="CASH",
                market="INDIA", instrument_type="SPOT", asset_class="EQUITY"):
    return SimpleNamespace(
        symbol=symbol, provider_symbol=symbol, active=active, exchange=exchange,
        segment=segment, market=market,
        instrument_type=SimpleNamespace(value=instrument_type),
        asset_class=SimpleNamespace(value=asset_class),
    )


def _daily_frame(rows=100):
    index = pd.date_range("2026-01-01", periods=rows, freq="D", tz="Asia/Kolkata")
    close = np.linspace(100, 150, rows)
    return pd.DataFrame({
        "Open": close - 0.2, "High": close + 1,
        "Low": close - 1, "Close": close,
        "Volume": np.full(rows, 100_000.0),
    }, index=index)


def _intraday_frame(rows=100):
    index = pd.date_range("2026-11-16 09:15", periods=rows, freq="5min", tz="Asia/Kolkata")
    close = np.linspace(100, 110, rows)
    return pd.DataFrame({
        "Open": close - 0.1, "High": close + 0.5,
        "Low": close - 0.5, "Close": close,
        "Volume": np.full(rows, 10_000.0),
    }, index=index)


def test_eligible_universe_includes_all_active_nse_cash_equities_without_cap():
    instruments = [_instrument(f"S{i:04d}") for i in range(275)]
    instruments += [
        _instrument("INACTIVE", active=False),
        _instrument("NFO", exchange="NFO", segment="STOCK_FUTURES", instrument_type="FUTURE"),
        _instrument("INDEX", asset_class="INDEX"),
    ]
    symbols = full_scan.eligible_nse_cash_symbols(instruments)
    assert len(symbols) == 275
    assert "S0000" in symbols and "S0274" in symbols
    assert "INACTIVE" not in symbols


def test_full_scan_attempts_each_symbol_and_evaluates_all_registered_strategies(monkeypatch):
    monkeypatch.setattr(full_scan, "classify_market_regime", lambda frame: {
        "regime": "TRENDING_BULLISH", "confidence": 0.8, "research_only": True,
    })
    monkeypatch.setattr(full_scan, "rank_adaptive_candidates", lambda candidates, regime, strategy_performance=None: candidates)
    monkeypatch.setattr(full_scan, "scan_candle_batch", lambda frames, **kwargs: {
        "strategies_evaluated": len(frames) * (8 if kwargs["horizon"] == "SWING" else 4),
        "candidates": [], "errors": [],
    })
    monkeypatch.setattr(full_scan, "add_intraday_strategy_features", lambda frame: frame)
    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )

    symbols = [_instrument(f"STOCK{i}") for i in range(31)]
    calls = []

    def fetch(symbol, period, interval):
        calls.append((symbol, period, interval))
        return _daily_frame() if interval == "1d" else _intraday_frame()

    result = full_scan.run_full_nse_multi_strategy_scan(
        symbols, candle_fetcher=fetch, benchmark_frame=_daily_frame()
    )
    assert result["universe_count"] == 31
    assert result["symbols_daily_fetched"] == 31
    assert result["symbols_intraday_fetched"] == 31
    assert result["strategies_evaluated"] == 31 * 12
    assert len(calls) == 62
    assert result["strategy_preferences_ignored"] is True
    assert result["research_only"] is True
    assert result["execution_performed"] is False


def test_intraday_scan_fetches_and_evaluates_intraday_only(monkeypatch):
    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(full_scan, "add_intraday_strategy_features", lambda frame: frame)
    observed = {}

    def scan(frames, **kwargs):
        observed["horizon"] = kwargs["horizon"]
        observed["strategy_ids"] = [
            item["strategy_id"] for item in full_scan.list_strategies(kwargs["horizon"])
        ]
        return {"strategies_evaluated": len(frames) * len(observed["strategy_ids"]),
                "candidates": [], "errors": []}

    monkeypatch.setattr(full_scan, "scan_candle_batch", scan)
    calls = []

    def fetch(symbol, period, interval):
        calls.append((period, interval))
        assert (period, interval) == ("5d", "5m")
        return _intraday_frame()

    result = full_scan.run_full_nse_horizon_scan(
        [_instrument("RELIANCE"), _instrument("TCS")],
        horizon="INTRADAY", candle_fetcher=fetch,
        benchmark_frame=_daily_frame(),
    )

    assert result["horizon"] == "INTRADAY"
    assert result["strategies_available"] == observed["strategy_ids"]
    assert len(result["strategies_available"]) == 4
    assert all(item.startswith("intraday.") for item in result["strategies_available"])
    assert observed["horizon"] == "INTRADAY"
    assert calls == [("5d", "5m"), ("5d", "5m")]
    assert result["strategies_evaluated"] == 8
    assert result["market_regime"] is None


def test_swing_scan_fetches_and_evaluates_swing_only(monkeypatch):
    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(full_scan, "classify_market_regime", lambda frame: {
        "regime": "TRENDING_BULLISH", "confidence": 0.8, "research_only": True,
    })
    monkeypatch.setattr(full_scan, "rank_adaptive_candidates", lambda candidates, regime, strategy_performance=None: candidates)
    observed = {}

    def scan(frames, **kwargs):
        observed["horizon"] = kwargs["horizon"]
        observed["strategy_ids"] = [
            item["strategy_id"] for item in full_scan.list_strategies(kwargs["horizon"])
        ]
        return {"strategies_evaluated": len(frames) * len(observed["strategy_ids"]),
                "candidates": [], "errors": []}

    monkeypatch.setattr(full_scan, "scan_candle_batch", scan)
    calls = []

    def fetch(symbol, period, interval):
        calls.append((period, interval))
        assert (period, interval) == ("6mo", "1d")
        return _daily_frame()

    result = full_scan.run_full_nse_horizon_scan(
        [_instrument("RELIANCE"), _instrument("TCS")],
        horizon="SWING", candle_fetcher=fetch,
        benchmark_frame=_daily_frame(),
    )

    assert result["horizon"] == "SWING"
    assert len(result["strategies_available"]) == 8
    assert all(item.startswith("swing.") for item in result["strategies_available"])
    assert observed["horizon"] == "SWING"
    assert calls == [("6mo", "1d"), ("6mo", "1d")]
    assert result["strategies_evaluated"] == 16


def test_horizon_scan_does_not_evaluate_symbols_with_missing_candles(monkeypatch):
    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    evaluated_frames = {}

    def scan(frames, **kwargs):
        evaluated_frames.update(frames)
        return {"strategies_evaluated": 0, "candidates": [], "errors": []}

    monkeypatch.setattr(full_scan, "scan_candle_batch", scan)

    def fetch(symbol, period, interval):
        if symbol == "BROKEN":
            raise RuntimeError("temporary provider failure")
        return _intraday_frame()

    result = full_scan.run_full_nse_horizon_scan(
        [_instrument("GOOD"), _instrument("BROKEN")],
        horizon="INTRADAY", candle_fetcher=fetch,
    )

    assert set(evaluated_frames) == {"GOOD"}
    assert result["symbols_fetched"] == 1
    assert result["symbols_with_no_data"] == ["BROKEN"]
    assert result["fetch_errors"][0]["symbol"] == "BROKEN"
    assert result["status"] == "COMPLETED_WITH_DATA_ERRORS"



def test_historical_fetches_run_concurrently_with_bounded_worker_pool(monkeypatch):
    import threading
    import time

    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(full_scan, "scan_candle_batch", lambda frames, **kwargs: {
        "strategies_evaluated": 8 * len(frames), "candidates": [], "errors": [],
    })
    monkeypatch.setattr(full_scan, "classify_market_regime", lambda frame: {
        "regime": "TRENDING_BULLISH", "confidence": 0.7, "research_only": True,
    })
    monkeypatch.setattr(
        full_scan, "rank_adaptive_candidates",
        lambda candidates, regime, strategy_performance=None: candidates,
    )

    lock = threading.Lock()
    active = 0
    peak_active = 0
    worker_threads = set()

    def fetch(symbol, period, interval):
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
            worker_threads.add(threading.current_thread().name)
        time.sleep(0.04)
        with lock:
            active -= 1
        return _daily_frame()

    instruments = [_instrument(f"S{i}") for i in range(12)]
    progress_threads = []
    result = full_scan.run_full_nse_horizon_scan(
        instruments, horizon="SWING", candle_fetcher=fetch,
        benchmark_frame=_daily_frame(), max_workers=3,
        progress_callback=lambda state: progress_threads.append(
            threading.current_thread().name
        ),
        chart_review_limit=0,
    )

    assert result["symbols_fetched"] == 12
    assert 2 <= peak_active <= 3
    assert len(worker_threads) >= 2
    assert set(progress_threads) == {threading.current_thread().name}


def test_historical_worker_count_is_bounded():
    import pytest

    with pytest.raises(ValueError, match="max_workers"):
        full_scan.run_full_nse_horizon_scan(
            [_instrument("RELIANCE")], horizon="SWING",
            candle_fetcher=lambda *args: _daily_frame(),
            benchmark_frame=_daily_frame(), max_workers=9,
        )

def test_horizon_scan_rejects_unknown_horizon():
    import pytest

    with pytest.raises(ValueError, match="horizon must be INTRADAY or SWING"):
        full_scan.run_full_nse_horizon_scan(
            [_instrument("RELIANCE")], horizon="US_INTRADAY",
            candle_fetcher=lambda *args: _intraday_frame(),
        )


def test_swing_scan_fetches_nifty_benchmark_but_intraday_does_not(monkeypatch):
    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(full_scan, "classify_market_regime", lambda frame: {
        "regime": "TRENDING_BULLISH", "confidence": 0.8, "research_only": True,
    })
    monkeypatch.setattr(
        full_scan, "rank_adaptive_candidates",
        lambda candidates, regime, strategy_performance=None: candidates,
    )
    monkeypatch.setattr(full_scan, "scan_candle_batch", lambda frames, **kwargs: {
        "strategies_evaluated": 0, "candidates": [], "errors": [],
    })
    calls = []

    class FakeProvider:
        def __init__(self):
            pass

        def get_historical_candles(self, symbol, *, period, interval, exchange,
                                   capability_db_path=None):
            calls.append((symbol, period, interval, exchange))
            return _daily_frame()

    monkeypatch.setattr(
        "data.providers.zerodha_provider.ZerodhaMarketDataProvider", FakeProvider
    )
    instruments = [_instrument("RELIANCE")]

    swing = full_scan.run_full_nse_horizon_scan(
        instruments, horizon="SWING",
        candle_fetcher=lambda *args: _daily_frame(),
    )
    assert swing["benchmark_available"] is False  # injected fetcher: no production provider
    assert calls == []

    # Exercise the production provider path for Swing.
    swing = full_scan.run_full_nse_horizon_scan(instruments, horizon="SWING")
    assert calls[0] == ("NIFTY 50", "6mo", "1d", "NSE")
    assert swing["benchmark_available"] is True
    assert swing["benchmark_symbol"] == "NIFTY 50"

    calls.clear()
    intraday = full_scan.run_full_nse_horizon_scan(
        instruments, horizon="INTRADAY",
        candle_fetcher=lambda *args: _intraday_frame(),
    )
    assert calls == []
    assert intraday["benchmark_available"] is None
    assert intraday["market_regime"] is None


def test_swing_scan_reports_benchmark_failure_without_failing_stock_scan(monkeypatch):
    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(full_scan, "scan_candle_batch", lambda frames, **kwargs: {
        "strategies_evaluated": 8 * len(frames), "candidates": [], "errors": [],
    })

    class FailingProvider:
        def get_historical_candles(self, symbol, **kwargs):
            if symbol == "NIFTY 50":
                raise RuntimeError("benchmark temporarily unavailable")
            return _daily_frame()

    monkeypatch.setattr(
        "data.providers.zerodha_provider.ZerodhaMarketDataProvider",
        FailingProvider,
    )
    result = full_scan.run_full_nse_horizon_scan(
        [_instrument("RELIANCE")], horizon="SWING",
    )

    assert result["symbols_fetched"] == 1
    assert result["benchmark_available"] is False
    assert "benchmark temporarily unavailable" in result["benchmark_error"]
    assert result["market_regime"]["regime"] == "UNCLASSIFIED"


def test_full_scan_builds_local_chart_reviews_for_top_unique_candidates(monkeypatch):
    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(full_scan, "classify_market_regime", lambda frame: {
        "regime": "TRENDING_BULLISH", "confidence": 0.7, "research_only": True,
    })
    monkeypatch.setattr(
        full_scan, "rank_adaptive_candidates",
        lambda candidates, regime, strategy_performance=None: candidates,
    )

    signal = SimpleNamespace(symbol="RELIANCE", score=82, strategy="SWING")
    candidate = {
        "signal": signal,
        "strategy_id": "swing.breakout",
        "strategy_name": "Breakout",
        "risk_sizing_status": "RESEARCH_ONLY",
    }
    monkeypatch.setattr(full_scan, "scan_candle_batch", lambda frames, **kwargs: {
        "strategies_evaluated": 8 * len(frames),
        "candidates": [candidate, candidate],
        "errors": [],
    })

    observed = {}

    class FakeAnalyst:
        def analyze(self, frame, *, symbol, timeframe, use_vision, max_candles):
            observed.update({
                "symbol": symbol, "timeframe": timeframe,
                "use_vision": use_vision, "max_candles": max_candles,
            })
            return SimpleNamespace(
                analysis={"symbol": symbol, "market_structure": {"trend": "UP"}},
                chart_png=b"local-chart-png",
            )

    monkeypatch.setattr(
        "ai_layer.market_analyst.service.MarketAnalyst", FakeAnalyst
    )
    result = full_scan.run_full_nse_horizon_scan(
        [_instrument("RELIANCE")],
        horizon="SWING",
        candle_fetcher=lambda *args: _daily_frame(),
        benchmark_frame=_daily_frame(),
        chart_review_limit=3,
    )

    assert result["chart_review_count"] == 1
    review = result["chart_reviews"][0]
    assert review["symbol"] == "RELIANCE"
    assert review["chart_png"] == b"local-chart-png"
    assert review["analysis"]["market_structure"]["trend"] == "UP"
    assert review["visual_status"] == "LOCAL_CHART_AND_OHLCV_ANALYSIS"
    assert observed == {
        "symbol": "RELIANCE", "timeframe": "1d",
        "use_vision": False, "max_candles": 250,
    }
    assert result["execution_performed"] is False


def test_quote_discovery_uses_multiple_adaptive_pathways_without_fixed_ceiling():
    symbols = [f"S{i:03d}" for i in range(100)]
    quotes = {}
    for i, symbol in enumerate(symbols):
        # Quiet baseline; independent high-volume, high-move and price-vs-average
        # outliers must all survive discovery.
        quotes[f"NSE:{symbol}"] = {
            "last_price": 100 + (i % 3),
            "average_price": 100,
            "volume": 1000 + i,
            "change": 0.1,
            "ohlc": {"open": 100, "high": 110, "low": 90},
        }
    quotes["NSE:S097"]["change"] = 8.0
    quotes["NSE:S098"]["average_price"] = 80
    quotes["NSE:S099"]["volume"] = 1_000_000

    selected, report = full_scan.discover_quote_candidates(
        symbols, {"quotes": quotes, "complete": True, "batch_errors": []},
    )
    assert {"S097", "S098", "S099"}.issubset(set(selected))
    assert report["quote_screen_complete"] is True
    assert report["quoted_symbols"] == 100
    assert report["selected_symbols"] == len(selected)


def test_partial_quote_screen_fetches_candidates_and_every_unresolved_symbol(monkeypatch):
    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(full_scan, "scan_candle_batch", lambda frames, **kwargs: {
        "strategies_evaluated": 8 * len(frames), "candidates": [], "errors": [],
    })
    symbols = [f"S{i:03d}" for i in range(100)]
    quotes = {
        f"NSE:{symbol}": {
            "last_price": 100 + i / 100, "average_price": 100,
            "volume": 1000 + i, "change": 0.1,
            "ohlc": {"open": 100, "high": 110, "low": 90},
        }
        for i, symbol in enumerate(symbols[:-1])
    }
    calls = []

    def fetch(symbol, period, interval):
        calls.append(symbol)
        return _daily_frame()

    result = full_scan.run_full_nse_horizon_scan(
        [_instrument(symbol) for symbol in symbols],
        horizon="SWING", candle_fetcher=fetch, benchmark_frame=_daily_frame(),
        quote_fetcher=lambda requested: {
            "quotes": quotes,
            "complete": False,
            "batch_errors": [{"batch": 1, "symbols": ["NSE:S099"], "error": "omitted quote"}],
        },
        chart_review_limit=0,
    )
    # Missing quotes remain in historical analysis, but do not force every
    # successfully quoted symbol into the historical fetch queue.
    assert "S099" in calls
    assert len(calls) == result["historical_analysis_universe_count"]
    assert len(calls) < len(symbols)
    assert result["quote_screen"]["partial_quote_coverage"] is True
    assert result["quote_screen"]["fallback_to_full_universe"] is False
    assert result["quote_screen"]["unresolved_quote_symbols"] == ["S099"]


def test_complete_quote_screen_selects_candidates_before_history_without_hard_cap(monkeypatch):
    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(full_scan, "scan_candle_batch", lambda frames, **kwargs: {
        "strategies_evaluated": 8 * len(frames), "candidates": [], "errors": [],
    })
    symbols = [f"S{i:03d}" for i in range(100)]
    quotes = {
        f"NSE:{symbol}": {
            "last_price": 100 + i, "average_price": 100, "volume": 1000 + i,
            "change": i / 2,
            "ohlc": {"open": 100, "high": 200, "low": 50},
        }
        for i, symbol in enumerate(symbols)
    }
    calls = []
    result = full_scan.run_full_nse_horizon_scan(
        [_instrument(symbol) for symbol in symbols],
        horizon="SWING",
        candle_fetcher=lambda symbol, period, interval: (calls.append(symbol) or _daily_frame()),
        benchmark_frame=_daily_frame(),
        quote_fetcher=lambda requested: {
            "quotes": quotes, "complete": True, "batch_errors": [],
        },
        chart_review_limit=0,
    )
    assert result["quote_screened_count"] == 100
    assert result["historical_analysis_universe_count"] > 0
    assert len(calls) == result["historical_analysis_universe_count"]
    assert len(calls) < 100
    assert result["universe_count"] == 100



def test_full_market_scan_ai_reviews_every_candidate_instead_of_truncating_at_25(monkeypatch):
    from ai_layer.policy import AIResearchBrief

    monkeypatch.setattr(
        "config.capabilities.require_capability", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(full_scan, "classify_market_regime", lambda frame: {
        "regime": "TRENDING_BULLISH", "confidence": 0.8, "research_only": True,
    })
    monkeypatch.setattr(
        full_scan, "rank_adaptive_candidates",
        lambda candidates, regime, strategy_performance=None: candidates,
    )
    candidates = []
    for index in range(31):
        signal = SimpleNamespace(
            symbol=f"SYM{index:03d}", strategy="SWING", score=100-index,
            entry_price=100.0, stop_loss=95.0, target_1=110.0,
            as_of="2026-11-29T10:00:00+05:30",
            data_source=full_scan.DATA_SOURCE,
            rationale=("Test setup",),
        )
        candidates.append({
            "signal": signal,
            "strategy_id": "swing.trend_following",
            "strategy_name": "Trend Following",
            "risk_sizing_status": "NOT_SIZED",
        })
    monkeypatch.setattr(full_scan, "scan_candle_batch", lambda frames, **kwargs: {
        "strategies_evaluated": len(frames) * 8,
        "candidates": candidates,
        "errors": [],
    })

    class FakeAI:
        def __init__(self):
            self.calls = []

        def analyze(self, **kwargs):
            context = kwargs["market_context"]
            self.calls.append(context)
            number = len(self.calls)
            summary = "Global shortlist synthesis." if "batch_findings" in context else f"Batch {number} review."
            return SimpleNamespace(
                brief=AIResearchBrief(
                    summary=summary,
                    evidence_refs=(),
                    risks=(),
                    uncertainties=(),
                ),
                budget_snapshot={"remaining_inr": 100},
                provider_cost_inr=0.1,
            )

    provider = FakeAI()
    result = full_scan.run_full_nse_horizon_scan(
        [_instrument(f"SYM{i:03d}") for i in range(31)],
        horizon="SWING",
        candle_fetcher=lambda *args: _daily_frame(),
        benchmark_frame=_daily_frame(),
        chart_review_limit=0,
        ai_service=provider,
        estimated_ai_cost_inr=2.0,
    )

    batch_calls = [item for item in provider.calls if "batch_number" in item]
    reviewed = [
        row["symbol"]
        for call in batch_calls
        for row in call["strategy_candidates"]
    ]
    assert len(reviewed) == 31
    assert len(set(reviewed)) == 31
    assert result["candidate_count"] == 31
    assert result["ai_candidate_scope"] == 31
    assert result["ai_candidate_total"] == 31
    assert result["ai_analysis_complete"] is True
    assert result["ai_global_ranking_complete"] is False
    assert result["ai_global_shortlist_complete"] is True
    assert result["ai_batches_completed"] == 2
    assert result["ai_batches_total"] == 2
    assert result["ai_summary"] == "Global shortlist synthesis."
    assert result["execution_performed"] is False


def test_relative_strength_missing_overlap_does_not_abort_stock_analysis():
    stock = _daily_frame(rows=10)
    benchmark = _daily_frame(rows=100)
    # Deliberately disjoint dates: this stock cannot receive a valid benchmark
    # comparison, but its own OHLCV history remains usable by other strategies.
    stock.index = stock.index + pd.Timedelta(days=500)

    result = full_scan.add_relative_strength(stock, benchmark)

    assert result.index.equals(stock.index)
    assert "RelativeStrength" in result.columns
    assert result["RelativeStrength"].isna().all()
    assert result["Close"].equals(stock["Close"])
