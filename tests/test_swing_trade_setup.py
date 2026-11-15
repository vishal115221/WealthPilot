import pytest

from scanner.swing_trade_setup import build_swing_trade_setup


def _scan(**overrides):
    result = {
        "close": 100.0,
        "atr14": 2.0,
        "sma20": 98.0,
        "sma50": 95.0,
        "rsi14": 60.0,
        "macd_hist": 0.5,
        "prior_20_low": 97.0,
        "signal": "BULLISH_SETUP",
        "score_coverage": "100%",
    }
    result.update(overrides)
    return result


def test_builds_daily_swing_entry_stop_and_targets():
    result = build_swing_trade_setup(_scan())
    assert result["entry_reference"] == 100.0
    assert result["entry_type"] == "LATEST_COMPLETED_DAILY_CLOSE_REFERENCE"
    assert result["stop_loss"] < result["entry_reference"]
    assert result["target_1"] > result["entry_reference"]
    assert result["target_2"] > result["target_1"]
    assert result["setup_status"] == "ELIGIBLE_FOR_PAPER_RISK_REVIEW"
    assert result["quantity"] is None
    assert result["research_only"] is True


def test_uses_tighter_valid_structural_stop():
    result = build_swing_trade_setup(_scan(prior_20_low=98.0))
    assert result["stop_method"] == "STRUCTURE"
    assert result["stop_loss"] == 97.5


@pytest.mark.parametrize("overrides", [
    {"sma20": 100.0},
    {"sma20": 97.0, "sma50": 98.0},
])
def test_rejects_unaligned_daily_trend(overrides):
    result = build_swing_trade_setup(_scan(**overrides))
    assert result["setup_status"] == "NOT_ELIGIBLE_TREND"


@pytest.mark.parametrize("overrides", [
    {"rsi14": 49.9},
    {"rsi14": 70.1},
    {"macd_hist": 0.0},
])
def test_rejects_weak_or_extended_momentum(overrides):
    result = build_swing_trade_setup(_scan(**overrides))
    assert result["setup_status"] == "NOT_ELIGIBLE_MOMENTUM"


@pytest.mark.parametrize("overrides", [
    {"signal": "NEUTRAL"},
    {"signal": "BULLISH_SETUP", "score_coverage": "79%"},
])
def test_requires_bullish_scanner_and_minimum_coverage(overrides):
    result = build_swing_trade_setup(_scan(**overrides))
    assert result["setup_status"] == "NOT_ELIGIBLE_SCANNER_SCORE"


def test_uses_tighter_atr_stop_when_structural_stop_is_too_far_away():
    result = build_swing_trade_setup(_scan(prior_20_low=94.0))
    assert result["stop_method"] == "ATR"
    assert result["stop_loss"] == 96.0
    assert result["setup_status"] == "ELIGIBLE_FOR_PAPER_RISK_REVIEW"


def test_transaction_costs_reduce_net_reward_risk():
    zero_cost = build_swing_trade_setup(_scan(), round_trip_cost_bps=0)
    with_cost = build_swing_trade_setup(_scan(), round_trip_cost_bps=20)
    assert with_cost["net_risk_reward_1"] < zero_cost["net_risk_reward_1"]
    assert with_cost["estimated_cost_per_share"] > 0


@pytest.mark.parametrize("overrides", [
    {"close": None},
    {"close": 0},
    {"atr14": None},
    {"sma20": None},
    {"rsi14": None},
])
def test_missing_or_invalid_daily_inputs_are_unavailable(overrides):
    result = build_swing_trade_setup(_scan(**overrides))
    assert result["setup_status"] == "UNAVAILABLE"
    assert result["entry_reference"] is None


def test_rejects_invalid_cost_assumption():
    result = build_swing_trade_setup(_scan(), round_trip_cost_bps=600)
    assert result["setup_status"] == "UNAVAILABLE"


def test_rejects_non_dictionary_input():
    with pytest.raises(TypeError, match="scan_result"):
        build_swing_trade_setup([])



def test_distant_unused_structural_stop_does_not_reject_tighter_atr_stop():
    result = build_swing_trade_setup(_scan(prior_20_low=90.0))
    assert result["stop_method"] == "ATR"
    assert result["setup_status"] == "ELIGIBLE_FOR_PAPER_RISK_REVIEW"
