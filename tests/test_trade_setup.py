import pytest

from scanner.trade_setup import build_intraday_trade_setup


def _scan(**overrides):
    result = {
        "last_intraday_close": 100.0,
        "atr14": 2.0,
        "daily_trend": "BULLISH",
        "15m_signal": "BULLISH",
        "5m_signal": "BULLISH",
        "timeframe_conflict": False,
        "data_status": "RECENT_HISTORICAL_DATA",
    }
    result.update(overrides)
    return result


def test_builds_atr_entry_stop_and_two_targets():
    result = build_intraday_trade_setup(_scan())
    assert result["entry_low"] == 100.0
    assert result["entry_high"] == 100.2
    assert result["stop_loss"] < result["entry_reference"]
    assert result["target_1"] > result["entry_reference"]
    assert result["target_2"] > result["target_1"]
    assert result["risk_reward_1"] == 1.5
    assert result["risk_reward_2"] == 2.5
    assert result["setup_status"] == "ELIGIBLE_FOR_PAPER_RISK_REVIEW"
    assert result["quantity"] is None


@pytest.mark.parametrize("overrides", [
    {"daily_trend": "NEUTRAL"},
    {"15m_signal": "BEARISH"},
    {"5m_signal": "NO_CLEAR"},
    {"timeframe_conflict": True},
])
def test_rejects_unaligned_timeframes(overrides):
    result = build_intraday_trade_setup(_scan(**overrides))
    assert result["setup_status"] == "NOT_ELIGIBLE_ALIGNMENT"
    assert result["entry_reference"] is not None


@pytest.mark.parametrize("data_status", [
    "STALE_DURING_MARKET_HOURS",
    "MARKET_CLOSED",
    "OUTSIDE_MARKET_HOURS",
])
def test_rejects_non_recent_data_for_paper_risk_review(data_status):
    result = build_intraday_trade_setup(_scan(data_status=data_status))
    assert result["setup_status"] == "NOT_ELIGIBLE_DATA_FRESHNESS"


def test_missing_or_invalid_market_data_returns_unavailable():
    assert build_intraday_trade_setup(_scan(atr14=None))["setup_status"] == "UNAVAILABLE"
    assert build_intraday_trade_setup(_scan(last_intraday_close=0))["setup_status"] == "UNAVAILABLE"
