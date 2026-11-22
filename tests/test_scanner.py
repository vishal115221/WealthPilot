import pandas as pd
import pytest

from scanner.scanner import score_latest_candle
from config.capabilities import set_capability_enabled, require_capability as real_require_capability, CapabilityDisabledError


def _uptrend_frame(rows=90):
    close = [100 + i * 0.8 for i in range(rows)]
    return pd.DataFrame({
        "Open": [value - 0.2 for value in close],
        "High": [value + 0.6 for value in close],
        "Low": [value - 0.5 for value in close],
        "Close": close,
        "Volume": [1000 + i * 2 for i in range(rows)],
    }, index=pd.date_range("2026-01-01", periods=rows, freq="B"))


def test_multifactor_scanner_returns_explainable_score():
    result = score_latest_candle(_uptrend_frame(), "TEST")

    assert result["symbol"] == "TEST"
    assert 0 <= result["score"] <= 100
    assert result["score_coverage"] == "100%"
    assert result["signal"] in {
        "BULLISH_SETUP", "BEARISH_SETUP", "NEUTRAL"
    }
    assert result["trend_score"] == 30
    assert result["components"]["trend"]["max"] == 30
    assert result["volume_score"] is not None
    assert result["atr14"] > 0
    assert result["prior_20_low"] > 0


def test_scanner_reports_missing_volume_and_normalizes_coverage():
    frame = _uptrend_frame().drop(columns=["Volume"])
    result = score_latest_candle(frame, "NO_VOLUME")

    assert result["score_coverage"] == "80%"
    assert result["volume_score"] is None
    assert "VOLUME_DATA_UNAVAILABLE" in result["risk_flags"]


def test_scanner_requires_sufficient_history():
    with pytest.raises(ValueError, match="50 valid daily candles"):
        score_latest_candle(_uptrend_frame(30), "SHORT_HISTORY")


def test_scanner_rejects_missing_ohlc_columns():
    with pytest.raises(ValueError, match="Missing required OHLC"):
        score_latest_candle(
            _uptrend_frame().drop(columns=["High"]),
            "BAD_DATA",
        )


def test_scanner_identifies_overbought_momentum():
    frame = _uptrend_frame()
    result = score_latest_candle(frame, "HOT")

    assert "RSI_OVERBOUGHT" in result["risk_flags"] or result["rsi14"] <= 70


def test_scan_symbol_labels_zerodha_historical_data_source(monkeypatch):
    import scanner.scanner as scanner_module

    monkeypatch.setattr(
        scanner_module,
        "fetch_history",
        lambda symbol, period="6mo": _uptrend_frame(),
    )
    result = scanner_module.scan_symbol("RELIANCE.NS")
    assert result["data_source"] == "Zerodha Kite historical candles"



def test_disabled_swing_capability_blocks_watchlist_before_fetch(tmp_path, monkeypatch):
    import scanner.scanner as scanner_module

    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.swing", False, db_path=capability_db)
    fetch_calls = []
    monkeypatch.setattr(
        scanner_module, "require_capability",
        lambda capability_id: real_require_capability(
            capability_id, db_path=capability_db
        ),
    )
    monkeypatch.setattr(
        scanner_module, "fetch_history",
        lambda *args, **kwargs: fetch_calls.append((args, kwargs)),
    )

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        scanner_module.scan_watchlist(["RELIANCE", "TCS"])

    assert fetch_calls == []
