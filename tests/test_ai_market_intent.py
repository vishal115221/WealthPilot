import pytest

from ai_layer.intent import classify_market_research_intent


@pytest.mark.parametrize(
    "question",
    [
        "can u analyse and tell me which stock is best foe swing trading on monday",
        "Which stock is best for swing trading next week?",
        "Give me the top swing candidates",
        "Find stocks for positional trading",
        "Find the best swing trading candidates in NSE. Analyse all strategies and charts before recommending stocks.",
        "Show me the strongest swing trade setups in NSE",
        "Scan NSE and recommend promising stocks for positional trading",
        "Rank the best stocks for delivery trading",
        "Analyse all NSE stocks and identify swing opportunities",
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
        "Scan NSE and identify the strongest intraday setups",
        "Recommend good stocks for intraday trading",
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
        "What are the best swing trading strategies?",
        "Teach me how to analyse stock charts",
        "",
        None,
    ],
)
def test_general_questions_do_not_trigger_market_scan(question):
    assert classify_market_research_intent(question) is None


@pytest.mark.parametrize(
    "question",
    [
        "Analyse and give me the best F&O stocks for Monday",
        "Find the best options trading candidates",
        "Recommend the strongest call and put options",
        "Scan NSE futures and options for swing trades",
        "Give me the top derivative trading setups",
    ],
)
def test_fno_candidate_questions_route_to_fno_scanner(question):
    assert classify_market_research_intent(question) == "FNO"
