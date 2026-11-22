import pytest

from config.capabilities import set_capability_enabled, CapabilityDisabledError
from scanner.signal_adapters import (
    intraday_result_to_signal,
    adapt_scan_result,
    list_strategy_adapters,
    swing_result_to_signal,
)


def scan_result(**overrides):
    result = {
        "symbol": "RELIANCE.NS",
        "rank_score": 8,
        "score_direction": "BULLISH",
        "intraday_as_of_ist": "2026-11-13T15:25:00+05:30",
        "data_source": "Yahoo Finance historical (third-party)",
        "data_status": "RECENT_HISTORICAL_DATA",
        "overall": "BULLISH_ALIGNMENT",
        "daily_trend": "BULLISH",
        "15m_signal": "BULLISH",
        "5m_signal": "BULLISH",
        "timeframe_conflict": False,
    }
    result.update(overrides)
    return result


def trade_setup(**overrides):
    result = {
        "setup_status": "ELIGIBLE_FOR_PAPER_RISK_REVIEW",
        "setup_reason": "All scanner checks passed; central risk review remains required.",
        "entry_reference": 101.0,
        "stop_loss": 98.0,
        "target_1": 105.5,
        "target_2": 108.5,
        "trigger_status": "WAIT_FOR_BREAK_ABOVE_LATEST_CANDLE_HIGH",
        "resistance_flag": "NO_NEARBY_RESISTANCE_FLAG",
    }
    result.update(overrides)
    return result


def test_adapts_eligible_intraday_setup_to_long_research_signal():
    signal = intraday_result_to_signal(scan_result(), trade_setup())
    assert signal.symbol == "RELIANCE"
    assert signal.strategy == "INTRADAY"
    assert signal.direction == "LONG"
    assert signal.score == 80
    assert signal.entry_price == 101.0
    assert signal.stop_loss == 98.0
    assert signal.target_1 == 105.5
    assert signal.research_only is True


@pytest.mark.parametrize("overrides", [
    {"score_direction": "BEARISH"},
    {"daily_trend": "NEUTRAL"},
    {"15m_signal": "BEARISH"},
    {"5m_signal": "NO_CLEAR"},
    {"timeframe_conflict": True},
    {"data_status": "STALE_DURING_MARKET_HOURS"},
])
def test_non_qualifying_scan_becomes_no_trade(overrides):
    signal = intraday_result_to_signal(
        scan_result(**overrides), trade_setup()
    )
    assert signal.direction == "NO_TRADE"
    assert signal.entry_price is None
    assert signal.stop_loss is None


def test_ineligible_setup_becomes_no_trade():
    signal = intraday_result_to_signal(
        scan_result(),
        trade_setup(setup_status="NOT_ELIGIBLE_STOP_TOO_WIDE"),
    )
    assert signal.direction == "NO_TRADE"
    assert "SETUP_NOT_ELIGIBLE_STOP_TOO_WIDE" in signal.risk_flags


@pytest.mark.parametrize("score", [-1, 11, True, "8"])
def test_rejects_invalid_intraday_rank_score(score):
    with pytest.raises(ValueError, match="rank_score"):
        intraday_result_to_signal(
            scan_result(rank_score=score), trade_setup()
        )


def test_rejects_missing_scan_metadata():
    result = scan_result()
    del result["intraday_as_of_ist"]
    with pytest.raises(ValueError, match="intraday_as_of_ist"):
        intraday_result_to_signal(result, trade_setup())


def test_marks_resistance_as_risk_flag():
    signal = intraday_result_to_signal(
        scan_result(),
        trade_setup(resistance_flag="RESISTANCE_BEFORE_TARGET_1"),
    )
    assert "RESISTANCE_BEFORE_TARGET_1" in signal.risk_flags


def test_rejects_non_dictionary_inputs():
    with pytest.raises(TypeError):
        intraday_result_to_signal([], trade_setup())



def test_unified_dispatcher_returns_registered_research_signal(tmp_path):
    signal = adapt_scan_result(
        "intraday", scan_result(), trade_setup(),
        db_path=tmp_path / "capabilities.db",
    )
    assert signal.strategy == "INTRADAY"
    assert signal.research_only is True


def test_unified_dispatcher_rejects_disabled_strategy(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=db)

    with pytest.raises(CapabilityDisabledError, match="Intraday scanner"):
        adapt_scan_result(
            "INTRADAY", scan_result(), trade_setup(), db_path=db
        )


def test_unified_dispatcher_rejects_disabled_market_dependency(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("market.india", False, db_path=db)

    with pytest.raises(CapabilityDisabledError, match="market.india"):
        adapt_scan_result(
            "INTRADAY", scan_result(), trade_setup(), db_path=db
        )


def test_unified_dispatcher_rejects_unregistered_strategy(tmp_path):
    with pytest.raises(ValueError, match="Unsupported strategy adapter"):
        adapt_scan_result(
            "AI_GENERATED", scan_result(), trade_setup(),
            db_path=tmp_path / "capabilities.db",
        )


def test_strategy_catalogue_reports_effective_availability(tmp_path):
    db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.swing", False, db_path=db)
    rows = {item["name"]: item for item in list_strategy_adapters(db_path=db)}

    assert rows["INTRADAY"]["available"] is True
    assert rows["SWING"]["available"] is False
    assert rows["SWING"]["research_only"] is True
    assert "disabled" in rows["SWING"]["blocked_reason"]



def test_unified_dispatcher_supports_swing_contract(tmp_path):
    scan = {
        "symbol": "RELIANCE.NS",
        "date": "2026-11-13",
        "score": 85,
        "score_coverage": "100%",
        "signal": "BULLISH_SETUP",
        "risk_flags": "NONE",
        "data_source": "Zerodha historical candles",
    }
    setup = {
        "setup_status": "ELIGIBLE_FOR_PAPER_RISK_REVIEW",
        "setup_reason": "Deterministic swing checks passed.",
        "entry_reference": 100.0,
        "stop_loss": 96.5,
        "target_1": 105.25,
        "target_2": 108.75,
        "research_only": True,
    }
    signal = adapt_scan_result(
        "SWING", scan, setup, db_path=tmp_path / "capabilities.db"
    )
    assert signal.strategy == "SWING"
    assert signal.direction == "LONG"
    assert signal.research_only is True
