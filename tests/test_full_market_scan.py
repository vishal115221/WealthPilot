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
