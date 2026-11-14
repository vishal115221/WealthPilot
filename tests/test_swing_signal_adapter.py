import pytest

from scanner.signal_adapters import swing_result_to_signal


def scan_result(**overrides):
    result = {
        "symbol": "RELIANCE.NS",
        "date": "2026-11-13",
        "score": 85,
        "score_coverage": "100%",
        "signal": "BULLISH_SETUP",
        "risk_flags": "NONE",
        "data_source": "Yahoo Finance historical (third-party)",
    }
    result.update(overrides)
    return result


def trade_setup(**overrides):
    result = {
        "setup_status": "ELIGIBLE_FOR_PAPER_RISK_REVIEW",
        "setup_reason": "Daily trend, momentum and risk checks passed.",
        "entry_reference": 100.0,
        "stop_loss": 96.5,
        "target_1": 105.25,
        "target_2": 108.75,
        "research_only": True,
    }
    result.update(overrides)
    return result


def test_adapts_eligible_swing_setup_to_long_research_signal():
    signal = swing_result_to_signal(scan_result(), trade_setup())
    assert signal.symbol == "RELIANCE"
    assert signal.strategy == "SWING"
    assert signal.direction == "LONG"
    assert signal.timeframe == "1d"
    assert signal.score == 85
    assert signal.score_coverage == 100
    assert signal.entry_price == 100.0
    assert signal.stop_loss == 96.5
    assert signal.target_1 == 105.25
    assert signal.research_only is True


@pytest.mark.parametrize("overrides", [
    {"signal": "NEUTRAL"},
    {"signal": "BEARISH_SETUP"},
    {"score": 69},
    {"score_coverage": "79%"},
])
def test_non_qualifying_daily_scan_becomes_no_trade(overrides):
    signal = swing_result_to_signal(scan_result(**overrides), trade_setup())
    assert signal.direction == "NO_TRADE"
    assert signal.entry_price is None
    assert signal.stop_loss is None


def test_ineligible_or_non_research_setup_becomes_no_trade():
    signal = swing_result_to_signal(
        scan_result(),
        trade_setup(setup_status="NOT_ELIGIBLE_MOMENTUM"),
    )
    assert signal.direction == "NO_TRADE"
    assert "SETUP_NOT_ELIGIBLE_MOMENTUM" in signal.risk_flags

    unsafe = swing_result_to_signal(
        scan_result(), trade_setup(research_only=False)
    )
    assert unsafe.direction == "NO_TRADE"


@pytest.mark.parametrize("score", [-1, 101, True, 85.5, "85"])
def test_rejects_invalid_swing_score(score):
    with pytest.raises(ValueError, match="score"):
        swing_result_to_signal(scan_result(score=score), trade_setup())


@pytest.mark.parametrize("coverage", ["bad", "101%", "-1%", ""])
def test_rejects_invalid_score_coverage(coverage):
    with pytest.raises(ValueError, match="score_coverage"):
        swing_result_to_signal(
            scan_result(score_coverage=coverage), trade_setup()
        )


def test_rejects_missing_scan_metadata():
    result = scan_result()
    del result["date"]
    with pytest.raises(ValueError, match="date"):
        swing_result_to_signal(result, trade_setup())


def test_carries_scanner_risk_flags_and_partial_coverage():
    signal = swing_result_to_signal(
        scan_result(
            score_coverage="80%",
            risk_flags="RSI_OVERBOUGHT, VOLUME_DATA_UNAVAILABLE",
        ),
        trade_setup(),
    )
    assert signal.direction == "LONG"
    assert "RSI_OVERBOUGHT" in signal.risk_flags
    assert "VOLUME_DATA_UNAVAILABLE" in signal.risk_flags
    assert "PARTIAL_SCORE_COVERAGE" in signal.risk_flags


def test_rejects_non_dictionary_inputs():
    with pytest.raises(TypeError):
        swing_result_to_signal([], trade_setup())
