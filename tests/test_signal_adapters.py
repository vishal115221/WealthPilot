import pytest

from scanner.signal_adapters import intraday_result_to_signal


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
