import pytest

from scanner.strategy_proposals import StrategyProposal, validate_strategy_proposal


def _proposal(**changes):
    values = {
        "name": "Volume Breakout",
        "hypothesis": "Breakouts with expanding volume may outperform in trending markets.",
        "family": "breakout",
        "timeframe": "daily",
        "universe": "NSE_EQUITY",
        "parameters": {"lookback": 20, "relative_volume_min": 1.5, "risk_tag": "moderate"},
        "rationale": "Test only after a completed daily candle.",
    }
    values.update(changes)
    return StrategyProposal(**values)


def test_proposal_is_immutable_research_metadata_with_stable_version():
    first = _proposal().to_record()
    second = _proposal().to_record()
    assert first["version_id"] == second["version_id"]
    assert first["execution_mode"] == "NON_EXECUTABLE_RESEARCH_SPEC"
    assert first["status"] == "PROPOSED"
    assert first["research_only"] is True
    assert first["live_trading_approved"] is False


def test_parameter_change_changes_version_id():
    first = _proposal().to_record()
    second = _proposal(parameters={"lookback": 30, "relative_volume_min": 1.5}).to_record()
    assert first["version_id"] != second["version_id"]


@pytest.mark.parametrize("changes, message", [
    ({"name": "x"}, "3-80"),
    ({"hypothesis": " "}, "cannot be empty"),
    ({"family": "arbitrary_python"}, "Unsupported strategy family"),
    ({"timeframe": "1m"}, "daily timeframe"),
    ({"universe": "US_STOCKS"}, "NSE_EQUITY"),
    ({"parameters": {"threshold": float("nan")}}, "finite"),
    ({"parameters": {"callable": object()}}, "JSON-safe"),
    ({"parameters": {"items": [1] * 101}}, "100 items"),
    ({"parameters": {"bad-key": 1}}, "simple identifiers"),
])
def test_invalid_proposals_are_rejected(changes, message):
    with pytest.raises(ValueError, match=message):
        _proposal(**changes).to_record()


def test_rejects_non_proposal_input():
    with pytest.raises(TypeError, match="StrategyProposal"):
        validate_strategy_proposal({})
