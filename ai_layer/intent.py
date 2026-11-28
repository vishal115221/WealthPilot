"""Intent routing for market-research questions in the WealthPilot assistant.

The router deliberately distinguishes requests to *select* trading candidates
from educational questions that merely mention a trading horizon.
"""

import re


def classify_market_research_intent(question: str) -> str | None:
    """Return SWING or INTRADAY for candidate-selection questions, else None."""
    if not isinstance(question, str) or not question.strip():
        return None

    text = re.sub(r"[^a-z0-9]+", " ", question.lower()).strip()
    words = set(text.split())

    # Candidate-selection language. Match both direct requests ("find stocks")
    # and comparative requests ("best swing trading candidates").
    selection_verbs = {
        "find", "show", "give", "list", "scan", "search", "identify",
        "recommend", "suggest", "rank", "select", "pick", "choose",
        "analyse", "analyze", "evaluate",
    }
    candidate_nouns = {
        "stock", "stocks", "share", "shares", "candidate", "candidates",
        "setup", "setups", "opportunity", "opportunities", "trade", "trades",
        "option", "options", "future", "futures", "derivative", "derivatives",
        "call", "calls", "put", "puts",
    }
    comparative_terms = {"best", "top", "strong", "good", "promising"}
    has_selection_verb = bool(words & selection_verbs)
    has_candidate_noun = bool(words & candidate_nouns)
    has_comparison = bool(words & comparative_terms)

    # Explicit combinations catch natural phrasing such as:
    # "best swing trading candidates", "find the best stocks", and
    # "analyse NSE for swing trade opportunities".
    explicit_candidate_phrases = (
        "best swing trading candidates",
        "swing trading candidates",
        "swing trade candidates",
        "best intraday candidates",
        "intraday trading candidates",
        "top swing candidates",
        "top intraday candidates",
        "stock recommendations",
        "market opportunities",
        "stocks to buy",
        "stocks to trade",
        "which stock",
        "which stocks",
    )
    has_candidate_intent = (
        any(phrase in text for phrase in explicit_candidate_phrases)
        or (has_selection_verb and has_candidate_noun)
        or (has_comparison and has_candidate_noun)
    )
    if not has_candidate_intent:
        return None

    # Derivatives requests must route to the dedicated F&O scanner, not the
    # cash-equity Swing/Intraday scanner.
    fno_terms = {"fno", "fo", "options", "option", "futures", "future", "derivatives", "derivative", "calls", "puts"}
    if words & fno_terms or "f&o" in question.lower() or "call option" in text or "put option" in text:
        return "FNO"

    if words & {"intraday", "daytrade", "daytrading"} or "day trade" in text or "day trading" in text:
        return "INTRADAY"
    if words & {"swing", "positional", "delivery"}:
        return "SWING"

    # Candidate-selection wording without an explicit horizon only defaults
    # to swing when the user specifies a future positional session.
    if any(term in text for term in ("trade tomorrow", "trading tomorrow", "for tomorrow", "next week", "monday")):
        return "SWING"
    return None
