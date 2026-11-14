import pytest

from scanner.strategy_contract import StrategySignal


def valid_signal(**overrides):
    values = {
        "symbol": "RELIANCE",
        "strategy": "SWING",
        "direction": "LONG",
        "timeframe": "1d",
        "score": 82,
        "score_coverage": 100,
        "as_of": "2026-11-13T15:30:00+05:30",
        "data_source": "Zerodha historical candles",
        "entry_price": 1400.0,
        "stop_loss": 1360.0,
        "target_1": 1460.0,
        "target_2": 1500.0,
        "rationale": ("Daily trend bullish",),
        "risk_flags": (),
    }
    values.update(overrides)
    return StrategySignal(**values)


def test_valid_swing_signal_is_research_only():
    signal = valid_signal()
    assert signal.strategy == "SWING"
    assert signal.direction == "LONG"
    assert signal.score == 82
    assert signal.research_only is True


def test_signal_serializes_to_dictionary():
    result = valid_signal().to_dict()
    assert result["symbol"] == "RELIANCE"
    assert result["strategy"] == "SWING"
    assert result["rationale"] == ("Daily trend bullish",)


@pytest.mark.parametrize("score", [-1, 101, True, 82.5])
def test_rejects_invalid_score(score):
    with pytest.raises(ValueError, match="Score"):
        valid_signal(score=score)


@pytest.mark.parametrize("coverage", [-1, 101, True, 80.5])
def test_rejects_invalid_score_coverage(coverage):
    with pytest.raises(ValueError, match="Score coverage"):
        valid_signal(score_coverage=coverage)


@pytest.mark.parametrize("field", ["symbol", "timeframe", "as_of", "data_source"])
@pytest.mark.parametrize("value", [None, "", "   ", 123])
def test_rejects_invalid_required_text(field, value):
    with pytest.raises(ValueError, match=field):
        valid_signal(**{field: value})


def test_rejects_stop_at_or_above_entry():
    with pytest.raises(ValueError, match="Stop loss"):
        valid_signal(stop_loss=1400.0)


def test_rejects_target_at_or_below_entry():
    with pytest.raises(ValueError, match="Target 1"):
        valid_signal(target_1=1400.0)


def test_rejects_target_two_below_target_one():
    with pytest.raises(ValueError, match="Target 2"):
        valid_signal(target_2=1450.0)


def test_rejects_entry_without_stop():
    with pytest.raises(ValueError, match="Entry and stop"):
        valid_signal(stop_loss=None)


def test_no_trade_signal_does_not_require_prices():
    signal = valid_signal(
        direction="NO_TRADE",
        entry_price=None,
        stop_loss=None,
        target_1=None,
        target_2=None,
    )
    assert signal.direction == "NO_TRADE"


def test_rejects_short_direction():
    with pytest.raises(ValueError, match="Unsupported direction"):
        valid_signal(direction="SHORT")


def test_rejects_live_signal():
    with pytest.raises(ValueError, match="research-only"):
        valid_signal(research_only=False)


@pytest.mark.parametrize("price", [0, -1, float("inf"), float("-inf"), float("nan"), True])
def test_rejects_invalid_price(price):
    with pytest.raises(ValueError):
        valid_signal(entry_price=price)


@pytest.mark.parametrize("field", ["rationale", "risk_flags"])
def test_rejects_non_tuple_explanations(field):
    with pytest.raises(ValueError, match=field):
        valid_signal(**{field: ["not", "a", "tuple"]})


def test_rejects_blank_explanation_items():
    with pytest.raises(ValueError, match="rationale entries"):
        valid_signal(rationale=("valid", " "))
