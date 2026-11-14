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


def test_uses_breakout_trigger_and_structure_stop_when_tighter():
    result = build_intraday_trade_setup(_scan(
        latest_high=101.0,
        latest_low=99.0,
        prior_20_low=99.5,
        prior_20_high=105.0,
    ))
    assert result["entry_trigger"] == 101.0
    assert result["entry_low"] == 101.0
    assert result["trigger_status"] == "WAIT_FOR_BREAK_ABOVE_LATEST_CANDLE_HIGH"
    assert result["stop_method"] == "STRUCTURE"
    assert result["stop_loss"] == 99.3
    assert result["resistance_flag"] == "RESISTANCE_BEFORE_TARGET_1"


def test_marks_excessively_wide_structure_stop_ineligible():
    result = build_intraday_trade_setup(_scan(
        latest_high=100.0,
        prior_20_low=94.0,
    ))
    assert result["setup_status"] == "NOT_ELIGIBLE_STOP_TOO_WIDE"


def test_transaction_costs_reduce_net_reward_risk():
    zero_cost = build_intraday_trade_setup(_scan(), round_trip_cost_bps=0)
    with_cost = build_intraday_trade_setup(_scan(), round_trip_cost_bps=20)
    assert with_cost["net_risk_reward_1"] < zero_cost["net_risk_reward_1"]
    assert with_cost["estimated_cost_per_share"] > 0


def test_rejects_invalid_cost_assumption():
    result = build_intraday_trade_setup(_scan(), round_trip_cost_bps=600)
    assert result["setup_status"] == "UNAVAILABLE"
