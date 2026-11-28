"""Intent routing for market-research questions in the WealthPilot assistant."""

import re


def classify_market_research_intent(question: str) -> str | None:
    """Return SWING or INTRADAY for candidate-selection questions, else None."""
    if not isinstance(question, str) or not question.strip():
        return None
    text = re.sub(r"[^a-z0-9]+", " ", question.lower()).strip()
    candidate_terms = (
        "best stock", "which stock", "top stock", "stocks to buy",
        "stock to buy", "best stocks", "top candidates", "stocks to trade",
        "stock to trade", "trade tomorrow", "trading tomorrow",
        "for tomorrow", "monday", "next week", "market opportunities",
        "give me stocks", "find stocks", "recommend stocks",
        "swing candidates", "intraday candidates", "positional candidates",
        "delivery candidates", "top swing", "top intraday", "top positional",
    )
    has_candidate_intent = any(term in text for term in candidate_terms)
    # A horizon word alone is not a request to select stocks. Only launch
    # market-data scans when the user explicitly asks for candidates.
    if not has_candidate_intent:
        return None
    if any(term in text for term in ("intraday", "day trade", "day trading")):
        return "INTRADAY"
    if any(term in text for term in ("swing", "positional", "delivery")):
        return "SWING"
    # Candidate-selection wording without a horizon defaults to intraday only
    # when the user explicitly mentions a near-term trading session.
    if any(term in text for term in ("trade tomorrow", "trading tomorrow", "for tomorrow", "monday")):
        return "SWING"
    return None
