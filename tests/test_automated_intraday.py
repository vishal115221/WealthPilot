import pandas as pd
import pytest

import scanner.automated_intraday as intraday_module
from config.capabilities import set_capability_enabled, require_capability as real_require_capability, CapabilityDisabledError

from scanner.automated_intraday import (
    MAX_SCAN_SYMBOLS,
    normalize_nse_symbol,
    assess_intraday_data_age,
    _directional_score,
    scan_intraday_symbol,
    scan_intraday_universe,
)


def _daily_frame(rows=80):
    close = [100 + i for i in range(rows)]
    return pd.DataFrame({
        "Open": [v - 0.2 for v in close],
        "High": [v + 0.5 for v in close],
        "Low": [v - 0.5 for v in close],
        "Close": close,
        "Volume": [100_000] * rows,
    }, index=pd.date_range("2026-07-01", periods=rows, freq="B", tz="UTC"))


def _intraday_frame():
    frames = []
    for day in range(5):
        index = pd.date_range(
            f"2026-11-{9 + day} 03:45", periods=75, freq="5min", tz="UTC"
        )
        close = [200 + day + i * 0.05 for i in range(75)]
        frames.append(pd.DataFrame({
            "Open": [v - 0.02 for v in close],
            "High": [v + 0.1 for v in close],
            "Low": [v - 0.1 for v in close],
            "Close": close,
            "Volume": [10_000 + i * 100 for i in range(75)],
        }, index=index))
    return pd.concat(frames)


def test_normalize_nse_symbol_adds_suffix_once():
    assert normalize_nse_symbol("reliance") == "RELIANCE.NS"
    assert normalize_nse_symbol("TCS.NS") == "TCS.NS"


def test_scan_intraday_symbol_returns_three_timeframe_context():
    result = scan_intraday_symbol(
        "RELIANCE",
        daily_fetcher=lambda *args, **kwargs: _daily_frame(),
        intraday_fetcher=lambda *args, **kwargs: _intraday_frame(),
    )
    assert result["symbol"] == "RELIANCE.NS"
    assert result["daily_trend"] == "BULLISH"
    assert result["15m_signal"] in {"BULLISH", "BEARISH", "NO_CLEAR"}
    assert result["5m_signal"] in {"BULLISH", "BEARISH", "NO_CLEAR"}
    assert result["research_only"] is True
    assert result["data_source"] == "Zerodha Kite historical candles"


def test_universe_scan_keeps_errors_and_sorts_results():
    results = scan_intraday_universe(
        ["RELIANCE", "BAD"],
        daily_fetcher=lambda symbol, **kwargs: (
            _daily_frame() if symbol == "RELIANCE.NS" else pd.DataFrame()
        ),
        intraday_fetcher=lambda *args, **kwargs: _intraday_frame(),
    )
    assert len(results) == 2
    assert results[0]["symbol"] == "RELIANCE.NS"
    assert results[1]["overall"] == "DATA_ERROR"


def test_universe_scan_rejects_more_than_limit():
    symbols = [f"STOCK{i}" for i in range(MAX_SCAN_SYMBOLS + 1)]
    with pytest.raises(ValueError, match="limited to"):
        scan_intraday_universe(symbols)


def test_universe_scan_rejects_empty_input():
    with pytest.raises(ValueError, match="at least one"):
        scan_intraday_universe([])



def test_scanner_exposes_weighted_score_and_ist_freshness():
    result = scan_intraday_symbol(
        "RELIANCE",
        daily_fetcher=lambda *args, **kwargs: _daily_frame(),
        intraday_fetcher=lambda *args, **kwargs: _intraday_frame(),
    )
    assert 0 <= result["rank_score"] <= 10
    assert result["score_direction"] in {"BULLISH", "BEARISH", "NO_CLEAR"}
    assert result["data_is_live"] is False
    assert result["data_status"] in {
        "MARKET_CLOSED", "OUTSIDE_MARKET_HOURS", "RECENT_HISTORICAL_DATA",
        "STALE_DURING_MARKET_HOURS",
    }
    assert result["intraday_as_of_ist"].endswith("+05:30")
    assert "daily_as_of_ist" in result


def test_data_age_flags_old_candle_during_nse_market_hours():
    result = assess_intraday_data_age(
        "2026-11-13T09:15:00+05:30",
        now="2026-11-13T11:00:00+05:30",
    )
    assert result["intraday_age_minutes"] == 105.0
    assert result["data_status"] == "STALE_DURING_MARKET_HOURS"
    assert result["data_is_live"] is False


def test_data_age_identifies_closed_market():
    result = assess_intraday_data_age(
        "2026-11-13T15:25:00+05:30",
        now="2026-11-14T10:00:00+05:30",
    )
    assert result["data_status"] == "MARKET_CLOSED"



def test_directional_score_penalizes_opposing_15m_signal():
    aligned, _ = _directional_score("BULLISH", "BULLISH_SETUP", "BULLISH_SETUP", 2.0)
    conflict, _ = _directional_score("BULLISH", "BEARISH_SETUP", "BULLISH_SETUP", 2.0)
    assert aligned == 10
    assert conflict == 4


def test_directional_score_penalizes_opposing_5m_signal():
    aligned, _ = _directional_score("BULLISH", "BULLISH_SETUP", "BULLISH_SETUP", 1.0)
    counter, _ = _directional_score("BULLISH", "BULLISH_SETUP", "BEARISH_SETUP", 1.0)
    assert aligned == 9
    assert counter == 4


def test_default_intraday_scanner_uses_zerodha_for_daily_and_intraday(monkeypatch):
    calls = []

    class FakeZerodhaProvider:
        def get_historical_candles(self, symbol, *, period, interval, exchange):
            calls.append((symbol, period, interval, exchange))
            return _daily_frame() if interval == "1d" else _intraday_frame()

    monkeypatch.setattr(
        "scanner.automated_intraday.ZerodhaMarketDataProvider",
        FakeZerodhaProvider,
    )
    result = scan_intraday_symbol("RELIANCE")

    assert result["data_source"] == "Zerodha Kite historical candles"
    assert calls == [
        ("RELIANCE.NS", "6mo", "1d", "NSE"),
        ("RELIANCE.NS", "5d", "5m", "NSE"),
    ]



def test_disabled_intraday_capability_blocks_symbol_scan_before_data_fetch(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=capability_db)
    fetch_calls = []

    monkeypatch.setattr(
        intraday_module, "require_capability",
        lambda capability_id: real_require_capability(
            capability_id, db_path=capability_db
        ),
    )

    def fetcher(*args, **kwargs):
        fetch_calls.append((args, kwargs))
        return _daily_frame()

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        scan_intraday_symbol(
            "RELIANCE",
            daily_fetcher=fetcher,
            intraday_fetcher=fetcher,
        )

    assert fetch_calls == []



def test_disabled_intraday_capability_blocks_universe_before_symbol_loop(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=capability_db)
    calls = []
    monkeypatch.setattr(
        intraday_module, "require_capability",
        lambda capability_id: real_require_capability(
            capability_id, db_path=capability_db
        ),
    )
    monkeypatch.setattr(
        intraday_module, "scan_intraday_symbol",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        scan_intraday_universe(["RELIANCE", "TCS"])

    assert calls == []
