import pytest

from config.capabilities import initialize_registry
from trading_modes.proposal_factory import build_trade_proposal_from_preview


@pytest.fixture
def capability_db(tmp_path):
    path = tmp_path / "capabilities.db"
    initialize_registry(path)
    return path


def intraday_scan(**overrides):
    values = {
        "symbol": "INFY.NS",
        "rank_score": 8,
        "score_direction": "BULLISH",
        "daily_trend": "BULLISH",
        "15m_signal": "BULLISH",
        "5m_signal": "BULLISH",
        "timeframe_conflict": False,
        "data_status": "RECENT_HISTORICAL_DATA",
        "intraday_as_of_ist": "2026-11-13T09:16:00+05:30",
        "data_source": "Zerodha Kite historical candles",
        "overall": "BULLISH",
    }
    values.update(overrides)
    return values


def intraday_setup(**overrides):
    values = {
        "setup_status": "ELIGIBLE_FOR_PAPER_RISK_REVIEW",
        "setup_reason": "Three timeframe alignment and stop checks passed.",
        "entry_reference": 100.0,
        "stop_loss": 95.0,
        "target_1": 107.5,
        "target_2": 112.5,
        "research_only": True,
    }
    values.update(overrides)
    return values


def preview(**overrides):
    values = {
        "symbol": "INFY.NS",
        "strategy": "INTRADAY",
        "preview_status": "READY_FOR_EXPLICIT_PAPER_APPROVAL",
        "research_only": True,
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "target_1": 107.5,
        "quantity": 10,
        "estimated_total_risk": 55.0,
    }
    values.update(overrides)
    return values


def test_builds_immutable_intraday_proposal_from_ready_preview(capability_db):
    result = build_trade_proposal_from_preview(
        intraday_scan(),
        intraday_setup(),
        preview(),
        strategy="INTRADAY",
        capability_db_path=capability_db,
    ).to_record()

    assert result["symbol"] == "INFY"
    assert result["market"] == "NSE"
    assert result["instrument_type"] == "CASH"
    assert result["horizon"] == "INTRADAY"
    assert result["direction"] == "LONG"
    assert result["score"] == 80
    assert result["quantity"] == 10
    assert result["max_loss_inr"] == 55.0
    assert result["research_only"] is True


def test_builds_swing_proposal_from_eligible_daily_signal(capability_db):
    scan = {
        "symbol": "TCS",
        "date": "2026-11-13",
        "score": 88,
        "score_coverage": "90%",
        "signal": "BULLISH_SETUP",
        "data_source": "Zerodha Kite historical candles",
    }
    setup = {
        "setup_status": "ELIGIBLE_FOR_PAPER_RISK_REVIEW",
        "setup_reason": "Trend, momentum and risk checks passed.",
        "entry_reference": 200.0,
        "stop_loss": 190.0,
        "target_1": 215.0,
        "research_only": True,
    }
    swing_preview = preview(
        symbol="TCS",
        strategy="SWING",
        entry_price=200.0,
        stop_loss=190.0,
        target_1=215.0,
        quantity=5,
        estimated_total_risk=55.0,
    )

    result = build_trade_proposal_from_preview(
        scan, setup, swing_preview, strategy="SWING",
        capability_db_path=capability_db,
    ).to_record()

    assert result["symbol"] == "TCS"
    assert result["horizon"] == "SWING"
    assert result["score"] == 88


def test_ineligible_preview_cannot_become_proposal(capability_db):
    with pytest.raises(ValueError, match="READY"):
        build_trade_proposal_from_preview(
            intraday_scan(),
            intraday_setup(),
            preview(preview_status="BLOCKED"),
            strategy="INTRADAY",
            capability_db_path=capability_db,
        )


def test_bearish_or_conflicted_signal_cannot_become_long_proposal(capability_db):
    with pytest.raises(ValueError, match="LONG"):
        build_trade_proposal_from_preview(
            intraday_scan(timeframe_conflict=True),
            intraday_setup(),
            preview(),
            strategy="INTRADAY",
            capability_db_path=capability_db,
        )


def test_preview_symbol_must_match_scanner_symbol(capability_db):
    with pytest.raises(ValueError, match="symbol"):
        build_trade_proposal_from_preview(
            intraday_scan(),
            intraday_setup(),
            preview(symbol="TCS"),
            strategy="INTRADAY",
            capability_db_path=capability_db,
        )


def test_preview_strategy_must_match_requested_strategy(capability_db):
    with pytest.raises(ValueError, match="strategy"):
        build_trade_proposal_from_preview(
            intraday_scan(),
            intraday_setup(),
            preview(strategy="SWING"),
            strategy="INTRADAY",
            capability_db_path=capability_db,
        )

def test_preview_prices_must_match_scanner_setup(capability_db):
    with pytest.raises(ValueError, match="does not match"):
        build_trade_proposal_from_preview(
            intraday_scan(),
            intraday_setup(),
            preview(entry_price=101.0),
            strategy="INTRADAY",
            capability_db_path=capability_db,
        )

