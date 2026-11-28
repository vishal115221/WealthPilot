import pytest

from ai_layer.intent import classify_market_research_intent


@pytest.mark.parametrize(
    "question",
    [
        "can u analyse and tell me which stock is best foe swing trading on monday",
        "Which stock is best for swing trading next week?",
        "Give me the top swing candidates",
        "Find stocks for positional trading",
    ],
)
def test_swing_candidate_questions_route_to_swing_scanner(question):
    assert classify_market_research_intent(question) == "SWING"


@pytest.mark.parametrize(
    "question",
    [
        "Which stock is best for intraday today?",
        "Give me top intraday stocks to trade",
        "Find stocks for day trading",
    ],
)
def test_intraday_candidate_questions_route_to_intraday_scanner(question):
    assert classify_market_research_intent(question) == "INTRADAY"


@pytest.mark.parametrize(
    "question",
    [
        "Explain what swing trading means",
        "Explain intraday trading",
        "What is positional trading?",
        "How does swing trading work?",
        "What is VWAP?",
        "How does a stop loss work?",
        "",
        None,
    ],
)
def test_general_questions_do_not_trigger_market_scan(question):
    assert classify_market_research_intent(question) is None
