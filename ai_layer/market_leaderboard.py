"""Read-only NSE cash-equity daily leaders from Zerodha quote snapshots.

This is a cross-sectional market leaderboard, not a prediction or trading signal.
It never accesses orders, positions or account credentials for AI context.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from config.capabilities import require_capabilities
from instruments.models import AssetClass, InstrumentType, Market
from instruments.store import InstrumentStore
from data.providers.zerodha_provider import ZerodhaMarketDataProvider

IST = ZoneInfo("Asia/Kolkata")
MAX_QUOTES_IN_CONTEXT = 15


def _is_regular_listed_equity(instrument):
    """Exclude fund/iNAV and rights-entitlement rows from the stock universe.

    Zerodha exposes ETFs and ordinary shares with the same NSE/EQ metadata,
    so use conservative name/symbol classification in addition to store filters.
    """
    import re

    symbol = str(instrument.provider_symbol or instrument.symbol or "").strip().upper()
    name = str(getattr(instrument, "company_name", "") or "").strip().upper()
    if not symbol:
        return False, "missing_symbol"
    if symbol.endswith("NAV"):
        return False, "inav_ticker"
    if re.search(r"(?:^|-)RE\d+(?:-BE)?$", symbol):
        return False, "rights_entitlement"
    # NSE debt/NCD securities use dedicated series such as N0, N1, etc.
    # They can appear in broker dumps beside cash equities but are not stocks.
    if re.search(r"-N[0-9]$", symbol):
        return False, "debt_security_series"
    fund_terms = (
        "ETF", "EXCHANGE TRADED FUND", "MUTUAL FUND",
        "INDEX FUND", "GOLD FUND", "SILVER FUND",
    )
    if any(term in name for term in fund_terms):
        return False, "fund_or_etf_name"
    return True, None


def is_daily_leaderboard_question(question: str) -> bool:
    """Recognize natural-language requests for today's/this-session leaders."""
    import re

    if not isinstance(question, str):
        return False
    text = " ".join(question.lower().replace("-", " ").split())
    temporal = bool(re.search(
        r"\b(today|todays|this session|right now|currently|at the moment)\b",
        text,
    ))

    # Match both "winner stock" and "which stock is winner today", as well as
    # common natural variants that put the instrument noun before the ranking.
    ranking_terms = (
        r"\b(?:winner|winning|gainer|gainers|top performer|top performers|"
        r"best performer|best performers|best performing|performed best|"
        r"performing best|strongest performer|strongest performers|"
        r"high performer|high performers|"
        r"outperform(?:s|ed|ing|er|ers)?|underperform(?:s|ed|ing|er|ers)?|"
        r"highest gaining|biggest gainer|loser|losers|looser|loosers|losing|loss making|decliner|decliners|declining|fell most|falling most|performed worst|"
        r"performing worst|biggest loser|worst performer|worst performers|"
        r"worst performing)\b"
    )
    # A ranking request without a time qualifier defaults to the current
    # trading session. This supports short follow-ups such as "only top
    # gainers" after a user has already asked about today's market.
    # Non-ranking research questions still fall through to normal chat.
    return bool(re.search(ranking_terms, text))


def format_daily_leaderboard_answer(leaderboard, question, limit=10):
    """Render verified quote rows directly; never ask an LLM to recreate rankings."""
    import re

    if not isinstance(leaderboard, dict):
        return "Market leaderboard data is unavailable."
    status = str(leaderboard.get("status") or "UNKNOWN").upper()
    if status == "UNAVAILABLE":
        detail = leaderboard.get("error") or "Zerodha quote retrieval failed."
        return f"**Live NSE leaderboard unavailable.** {detail}"
    rows_key = (
        "laggards"
        if re.search(r"\\b(loser|losers|looser|loosers|losing|decliner|decliners|declining|fell|falling)\\b", str(question).lower())
        else "leaders"
    )
    rows = leaderboard.get(rows_key) or []
    title = "Top NSE active-stock losers" if rows_key == "laggards" else "Top NSE active-stock gainers"
    market_date = leaderboard.get("market_date") or "unknown"
    as_of = leaderboard.get("as_of") or "unknown"
    quoted = int(leaderboard.get("quoted_count") or 0)
    universe = int(leaderboard.get("universe_count") or 0)
    complete = bool(leaderboard.get("coverage_complete"))
    coverage = "Complete" if complete else "Partial — provisional ranking"
    lines = [
        f"### {title} — {market_date}",
        f"**Coverage:** {coverage} ({quoted:,}/{universe:,} eligible symbols quoted)",
        f"**As of:** {as_of}  ",
        f"**Source:** {leaderboard.get('source') or 'Zerodha Kite quote snapshots'}",
    ]
    if not rows:
        lines.append("\nNo eligible, valid quote rows are available for this ranking.")
    else:
        lines.extend([
            "",
            "| Rank | Symbol | Last price | Previous close | Daily change | Volume | Quote date |",
            "|---:|---|---:|---:|---:|---:|---|",
        ])
        for rank, row in enumerate(rows[:max(1, min(int(limit), 50))], start=1):
            lines.append(
                f"| {rank} | {row.get('symbol', '—')} | "
                f"₹{float(row.get('last_price') or 0):,.2f} | "
                f"₹{float(row.get('previous_close') or 0):,.2f} | "
                f"{float(row.get('change_pct') or 0):+.2f}% | "
                f"{int(row.get('volume') or 0):,} | {row.get('quote_date') or 'unknown'} |"
            )
    excluded = int(leaderboard.get("excluded_count") or 0)
    if excluded:
        lines.append(f"\nExcluded non-equity/ineligible instruments: {excluded:,}.")
    anomalies = leaderboard.get("anomalies_requiring_review") or []
    if anomalies:
        lines.append(
            f"\n{len(anomalies)} extreme-move instrument(s) were separated for manual review "
            f"and are not included in this ranking."
        )
    if not complete:
        lines.append(
            "\n**Important:** Quote coverage is incomplete or stale. This is not a definitive "
            "market-wide ranking; missing symbols may change the order."
        )
    lines.append("\nResearch data only — not a buy/sell recommendation.")
    return "\n".join(lines)


def fetch_nse_daily_leaderboard(
    *,
    instrument_store=None,
    provider=None,
    now=None,
    limit=MAX_QUOTES_IN_CONTEXT,
    progress_callback=None,
):
    """Fetch and rank available NSE cash-equity quote snapshots by daily change %.

    Partial quote batches are reported as partial coverage and are never
    described as a complete-market winner. Provider and store are injectable
    for deterministic tests.
    """
    require_capabilities(("market.india", "exchange.nse", "segment.nse_cash"))
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise ValueError("limit must be an integer from 1 to 50.")
    current = now or datetime.now(IST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=IST)
    else:
        current = current.astimezone(IST)

    store = instrument_store or InstrumentStore()
    instruments = store.list_instruments(
        market=Market.INDIA, exchange="NSE", segment="CASH",
        asset_class=AssetClass.EQUITY, instrument_type=InstrumentType.SPOT,
        active_only=True,
    )
    eligible_instruments = []
    excluded_instruments = []
    for instrument in instruments:
        eligible, reason = _is_regular_listed_equity(instrument)
        if eligible:
            eligible_instruments.append(instrument)
        else:
            excluded_instruments.append({
                "symbol": str(instrument.provider_symbol or instrument.symbol or "").strip().upper(),
                "reason": reason,
            })
    symbols = sorted({
        str(item.provider_symbol or item.symbol).strip().upper()
        for item in eligible_instruments
    })
    if not symbols:
        return {
            "status": "NO_UNIVERSE", "message": "No active NSE cash-equity instruments are loaded.",
            "universe_count": 0, "quoted_count": 0, "coverage_complete": False,
            "excluded_count": len(excluded_instruments),
            "excluded_instruments": excluded_instruments[:50],
            "leaders": [], "as_of": current.isoformat(), "source": "Zerodha Kite quote snapshots",
        }

    market_data = provider or ZerodhaMarketDataProvider()
    snapshot = market_data.get_quotes_batched(
        symbols, exchange="NSE", batch_size=500,
        progress_callback=progress_callback,
    )
    quotes = snapshot.get("quotes") or {}
    rows = []
    for symbol in symbols:
        quote = quotes.get(f"NSE:{symbol}") or quotes.get(symbol)
        if not isinstance(quote, dict):
            continue
        try:
            last = float(quote.get("last_price") or 0)
            previous_close = float((quote.get("ohlc") or {}).get("close") or 0)
        except (TypeError, ValueError):
            continue
        if last <= 0 or previous_close <= 0:
            continue
        # Kite's quote.change is an absolute rupee move, not a percentage.
        change_pct = ((last - previous_close) / previous_close) * 100.0
        quote_timestamp = (
            quote.get("timestamp") or quote.get("last_trade_time")
            or quote.get("last_trade_timestamp")
        )
        if hasattr(quote_timestamp, "isoformat"):
            quote_timestamp = quote_timestamp.isoformat()
        elif quote_timestamp is not None:
            quote_timestamp = str(quote_timestamp)
        timestamp_date = None
        if quote_timestamp:
            try:
                parsed_timestamp = datetime.fromisoformat(
                    quote_timestamp.replace("Z", "+00:00")
                )
                if parsed_timestamp.tzinfo is None:
                    parsed_timestamp = parsed_timestamp.replace(tzinfo=IST)
                timestamp_date = parsed_timestamp.astimezone(IST).date().isoformat()
            except (TypeError, ValueError):
                timestamp_date = None
        rows.append({
            "symbol": symbol,
            "last_price": round(last, 2),
            "previous_close": round(previous_close, 2),
            "change_pct": round(change_pct, 2),
            "change_inr": round(last - previous_close, 2),
            "volume": int(quote.get("volume") or 0),
            "quote_timestamp": quote_timestamp,
            "quote_date": timestamp_date,
            "quote_is_for_requested_market_date": timestamp_date == current.date().isoformat(),
        })
    # Very large one-session moves can be real, but are also common symptoms
    # of special-security classification, corporate actions or bad quote data.
    # Keep them visible for review, but do not let an unverified outlier become
    # the headline "market winner".
    anomalies = [
        item for item in rows
        if abs(item["change_pct"]) > 100.0
    ]
    anomaly_symbols = {item["symbol"] for item in anomalies}
    ranked_rows = [
        item for item in rows if item["symbol"] not in anomaly_symbols
    ]
    ranked_rows.sort(
        key=lambda item: (item["change_pct"], item["volume"], item["symbol"]),
        reverse=True,
    )
    anomalies.sort(
        key=lambda item: (abs(item["change_pct"]), item["volume"]),
        reverse=True,
    )
    complete = (
        bool(snapshot.get("complete"))
        and len(rows) == len(symbols)
        and all(item["quote_is_for_requested_market_date"] for item in rows)
    )
    status = "COMPLETED" if complete else ("PARTIAL" if rows else "NO_QUOTES")
    return {
        "status": status,
        "as_of": current.isoformat(),
        "market_date": current.date().isoformat(),
        "source": "Zerodha Kite quote snapshots",
        "universe_count": len(symbols),
        "eligible_stock_count": len(symbols),
        "excluded_count": len(excluded_instruments),
        "excluded_instruments": excluded_instruments[:50],
        "quoted_count": len(rows),
        "coverage_complete": complete,
        "batch_errors": (snapshot.get("batch_errors") or [])[:5],
        "leaders": ranked_rows[:limit],
        "laggards": sorted(ranked_rows, key=lambda item: (item["change_pct"], -item["volume"]))[:limit],
        "anomalies_requiring_review": anomalies[:limit],
        "anomaly_threshold_pct": 100.0,
        "research_only": True,
        "execution_authority": False,
        "note": (
            "Complete coverage of the stored active NSE cash-equity catalogue; extreme moves are separated for review."
            if complete else
            "Partial or missing quote coverage. Do not claim these are definitive market-wide winners."
        ),
    }
