"""Persistent, conservative RSS news ingestion for NSE research.

Feeds are configured explicitly through WEALTHPILOT_NEWS_FEEDS (semicolon-separated
HTTP(S) RSS/Atom URLs). Feed items remain UNVERIFIED_FEED until independently
confirmed; this module never creates trade instructions or execution authority.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sqlite3
import ssl
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

import certifi
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_DB_PATH = Path("data/market_news.sqlite3")
USER_AGENT = "WealthPilotNewsResearch/1.0"
MAX_FEED_BYTES = 2_000_000
MAX_ITEMS_PER_FEED = 100

POSITIVE_TERMS = ("order win", "contract win", "wins a major contract", "wins contract", "secures contract", "profit rises", "profit jumps", "earnings beat", "upgrade", "approval", "capacity expansion", "acquisition", "buyback", "dividend", "fund raise", "fundraising")
NEGATIVE_TERMS = ("penalty", "ban", "default", "downgrade", "profit falls", "loss widens", "earnings miss", "resignation", "resigns", "fraud investigation", "fraud allegations", "fraud charges", "accounting fraud", "market manipulation", "regulatory action", "order cancelled", "cancellation", "debt stress")
# Reserve HIGH for events with plausible severe solvency, integrity or market-access
# consequences. Regulator names, routine results, deals and ordinary order wins
# are not inherently high impact.
HIGH_IMPACT_TERMS = (
    "insolvency", "bankruptcy", "payment default", "loan default",
    "fraud investigation", "fraud allegations", "fraud charges",
    "accounting fraud", "investment fraud", "market manipulation", "trading suspension",
    "winding up", "wilful defaulter", "ponzi scheme", "license cancelled",
    "licence cancelled", "license cancellation", "licence cancellation",
)

EVENT_CATEGORY_RULES = {
    "FINANCIAL_DISTRESS": (
        "insolvency", "bankruptcy", "payment default", "loan default",
        "accounting fraud", "fraud investigation", "fraud allegations",
        "fraud charges", "investment fraud", "market manipulation",
        "trading suspension", "winding up", "wilful defaulter", "ponzi scheme",
        "license cancelled", "licence cancelled",
    ),
    "LEGAL_LITIGATION": (
        "recovery certificate", "notice of attachment", "attachment of",
        "appeal no", "court", "tribunal", "litigation", "adjudication",
        "notice of demand", "release order", "legal proceedings",
    ),
    "MARKET_OPERATIONS": (
        "repo auction", "variable rate repo", "treasury bill",
        "government securities", "underwriting auction", "auction results",
        "liquidity adjustment facility", "auction of state government securities",
    ),
    "MACRO_POLICY": (
        "monetary policy", "policy rate", "repo rate", "inflation",
        "gross domestic product", "gdp", "consumer price index", "cpi",
        "wholesale price index", "wpi", "statistical supplement", "weekly bulletin",
    ),
    "SECTOR_DEVELOPMENT": (
        "msme", "flow of credit", "sector outlook", "industry outlook",
        "industry review", "sector review", "credit growth",
    ),
    "CORPORATE_ACTION": (
        "dividend", "buyback", "bonus issue", "stock split", "rights issue",
        "merger", "acquisition", "demerger", "fundraising", "fund raise",
        "preferential issue", "scheme of arrangement",
    ),
    "EARNINGS": (
        "quarterly results", "annual results", "financial results", "earnings",
        "profit", "revenue", "guidance", "results for the quarter",
    ),
    "CONTRACT_ORDER": (
        "order win", "contract win", "wins a major contract", "wins contract",
        "secures contract", "letter of award", "project award", "work order",
    ),
    "MANAGEMENT": (
        "resignation", "resigns", "appointed as", "appointment of",
        "chief executive officer", "managing director", "board of directors",
        "key managerial personnel",
    ),
}


# Official exchange/regulator feeds provide a useful zero-configuration baseline.
# Feed publishers control availability and may change endpoints; failures are
# surfaced individually and never interpreted as a clean market-news signal.
DEFAULT_NEWS_FEEDS = (
    "https://archives.nseindia.com/content/RSS/Online_announcements.xml",
    "https://www.bseindia.com/data/xml/announcements.aspx",
    "https://www.sebi.gov.in/sebirss.xml",
    "https://rbi.org.in/pressreleases_rss.xml",
)


def configured_feeds(value: str | None = None) -> list[str]:
    raw = (
        (os.getenv("WEALTHPILOT_NEWS_FEEDS") or ";".join(DEFAULT_NEWS_FEEDS))
        if value is None else value
    )
    feeds = []
    for item in raw.split(";"):
        url = item.strip()
        if not url:
            continue
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Every news feed must be an absolute HTTP(S) URL.")
        if url not in feeds:
            feeds.append(url)
    return feeds


def _text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    value = html.unescape("".join(element.itertext()))
    value = re.sub(
        r"<(script|style)\b[^>]*>.*?</\1>",
        " ",
        value,
        flags=re.IGNORECASE | re.DOTALL,
    )
    value = re.sub(r"<[^>]*>", " ", value)
    return " ".join(value.split())


def _parse_date(value: str) -> str:
    if not value:
        return ""
    normalized = value.strip()
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(normalized)
        except (TypeError, ValueError, OverflowError):
            parsed = None
        if parsed is None:
            # SEBI RSS uses e.g. "27 Nov, 2026 +0530", which is not
            # accepted by email.utils.parsedate_to_datetime.
            for date_format in (
                "%d %b, %Y %z",
                "%d %b, %Y %H:%M:%S %z",
                "%d %B, %Y %z",
                "%d %B, %Y %H:%M:%S %z",
            ):
                try:
                    parsed = datetime.strptime(normalized, date_format)
                    break
                except ValueError:
                    continue
            if parsed is None:
                return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def parse_feed(xml_bytes: bytes, feed_url: str) -> list[dict]:
    """Parse RSS 2.0 or Atom entries without executing embedded content."""
    if len(xml_bytes) > MAX_FEED_BYTES:
        raise ValueError("News feed exceeds the configured size limit.")
    root = ET.fromstring(xml_bytes)
    rows = []
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1].lower()
        if tag not in {"item", "entry"}:
            continue
        fields = {child.tag.rsplit("}", 1)[-1].lower(): child for child in list(node)}
        title = _text(fields.get("title"))
        summary_node = next((fields.get(key) for key in ("description", "summary", "content") if fields.get(key) is not None), None)
        summary = _text(summary_node)
        link_node = fields.get("link")
        link = ""
        if link_node is not None:
            link = (link_node.attrib.get("href") or _text(link_node)).strip()
        if not link:
            link = _text(fields.get("guid") or fields.get("id"))
        published_node = next((fields.get(key) for key in ("published", "pubdate", "updated", "date") if fields.get(key) is not None), None)
        published = _text(published_node)
        if title and link:
            rows.append({
                "title": title[:500], "summary": summary[:4000],
                "url": link[:2000], "published_at": _parse_date(published),
                "source_domain": (urlparse(feed_url).hostname or "").lower(),
            })
        if len(rows) >= MAX_ITEMS_PER_FEED:
            break
    return rows


def _normalized_news_text(value: str) -> str:
    """Normalize feed text and strip HTML before phrase matching."""
    plain = html.unescape(re.sub(r"<[^>]*>", " ", str(value or "")))
    return re.sub(r"[^a-z0-9]+", " ", plain.lower()).strip()


def _has_phrase(normalized_text: str, phrase: str) -> bool:
    normalized_phrase = _normalized_news_text(phrase)
    if not normalized_phrase:
        return False
    return bool(re.search(
        rf"(?<![a-z0-9]){re.escape(normalized_phrase)}(?![a-z0-9])",
        normalized_text,
    ))


def classify_event(title: str, summary: str = "", source_domain: str = "") -> dict:
    # Headlines express the event being announced. Long regulator summaries
    # often contain tables, boilerplate and contextual words that must not
    # independently determine sentiment, impact or event category.
    headline = _normalized_news_text(title)
    positive = [term for term in POSITIVE_TERMS if _has_phrase(headline, term)]
    negative = [term for term in NEGATIVE_TERMS if _has_phrase(headline, term)]
    sentiment = "MIXED" if positive and negative else ("POSITIVE" if positive else ("NEGATIVE" if negative else "NEUTRAL"))
    severe_event = any(_has_phrase(headline, term) for term in HIGH_IMPACT_TERMS)
    impact = "HIGH" if severe_event else ("MEDIUM" if positive or negative else "LOW")

    event_category = "GENERAL"
    for category, phrases in EVENT_CATEGORY_RULES.items():
        if any(_has_phrase(headline, phrase) for phrase in phrases):
            event_category = category
            break
    if event_category == "GENERAL" and any(
        phrase in headline for phrase in ("circular", "directions", "amendment", "regulatory", "compliance", "notice", "order")
    ):
        event_category = "REGULATORY"
    if event_category == "GENERAL" and any(
        token in str(source_domain or "").lower() for token in ("sebi.gov.in", "rbi.org.in")
    ):
        event_category = "REGULATORY"

    return {
        "sentiment": sentiment,
        "impact": impact,
        "event_category": event_category,
        "matched_positive_terms": positive,
        "matched_negative_terms": negative,
    }


def map_symbols(text: str, symbol_aliases: dict[str, list[str]] | None = None) -> list[str]:
    """Match unique company aliases case-insensitively; require uppercase ticker tokens.

    Ambiguous issuer names shared by multiple instruments are deliberately not
    assigned to any symbol. Explicit uppercase ticker tokens remain usable.
    """
    aliases = symbol_aliases or {}

    def normalize_match(value: str) -> str:
        # "&" and "and" are interchangeable in common legal issuer names.
        value = re.sub(r"\\s*&\\s*", " AND ", str(value))
        tokens = re.sub(r"[^A-Z0-9]+", " ", value.upper()).split()
        tokens = ["LTD" if token == "LIMITED" else token for token in tokens]
        tokens = ["PVT" if token == "PRIVATE" else token for token in tokens]
        return " ".join(tokens)

    normalized = f" {normalize_match(text)} "
    # "Bank of India" is a substring of the regulator's name "Reserve Bank
    # of India"; that regulator reference must not identify the listed bank.
    normalized = normalized.replace(" RESERVE BANK OF INDIA ", " ")

    alias_owners: dict[str, set[str]] = {}
    for symbol, names in aliases.items():
        ticker = str(symbol).strip().upper()
        if not ticker:
            continue
        for name in names or []:
            token = normalize_match(name)
            if token:
                alias_owners.setdefault(token, set()).add(ticker)

    found = set()
    for symbol in aliases:
        ticker = str(symbol).strip().upper()
        if not ticker:
            continue
        ticker_pattern = re.compile(
            rf"(?<![A-Za-z0-9]){re.escape(ticker)}(?![A-Za-z0-9])"
        )
        ticker_match = bool(ticker_pattern.search(text))
        alias_match = any(
            len(alias_owners.get(token, ())) == 1
            and ticker in alias_owners[token]
            and f" {token} " in normalized
            for token in (normalize_match(name) for name in aliases.get(symbol) or [])
        )
        if ticker_match or alias_match:
            found.add(ticker)
    return sorted(found)


def load_verified_symbol_aliases(instrument_db_path: str | Path = Path("data/instruments.db")) -> dict[str, list[str]]:
    """Load issuer names from the locally refreshed Zerodha NSE cash master.

    The importer stores the broker-provided name field on NSE cash equities.
    No fuzzy inference or guessed company-to-ticker mapping is performed.
    """
    path = Path(instrument_db_path)
    if not path.exists():
        return {}
    try:
        # InstrumentStore performs the additive company_name migration for
        # existing local catalogues before the read.
        from instruments.store import InstrumentStore
        instruments = InstrumentStore(path).list_instruments(
            market="INDIA", exchange="NSE", segment="CASH",
            asset_class="EQUITY", instrument_type="SPOT", active_only=True
        )
    except (sqlite3.Error, OSError, ValueError):
        return {}
    aliases: dict[str, list[str]] = {}
    for instrument in instruments:
        key = str(instrument.symbol).strip().upper()
        name = str(instrument.company_name or "").strip()
        if key and name:
            aliases.setdefault(key, [])
            if name not in aliases[key]:
                aliases[key].append(name)
    return aliases


def merge_symbol_aliases(*mappings: dict[str, list[str]]) -> dict[str, list[str]]:
    """Merge explicit user aliases with broker-master issuer names."""
    merged: dict[str, list[str]] = {}
    for mapping in mappings:
        if not isinstance(mapping, dict):
            raise ValueError("Symbol aliases must be a JSON object.")
        for symbol, names in mapping.items():
            key = str(symbol).strip().upper()
            if not key or not isinstance(names, list):
                raise ValueError("Each symbol alias entry must map a symbol to a list of names.")
            merged.setdefault(key, [])
            for name in names:
                value = str(name).strip()
                if value and value not in merged[key]:
                    merged[key].append(value)
    return merged


def load_configured_symbol_aliases(
    instrument_db_path: str | Path = Path("data/instruments.db"),
    aliases_json: str | None = None,
) -> dict[str, list[str]]:
    """Combine broker-master issuer names with explicit, reviewed aliases."""
    raw = os.getenv("WEALTHPILOT_NEWS_SYMBOL_ALIASES", "{}") if aliases_json is None else aliases_json
    try:
        explicit = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("WEALTHPILOT_NEWS_SYMBOL_ALIASES must be a JSON object.") from exc
    if not isinstance(explicit, dict) or any(
        not isinstance(value, list) for value in explicit.values()
    ):
        raise ValueError("WEALTHPILOT_NEWS_SYMBOL_ALIASES must map symbols to JSON lists of company names.")
    return merge_symbol_aliases(
        load_verified_symbol_aliases(instrument_db_path),
        explicit,
    )


def initialize_store(db_path: str | Path = DEFAULT_DB_PATH) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as con:
        con.execute("""CREATE TABLE IF NOT EXISTS market_news_events (
            event_id TEXT PRIMARY KEY, title TEXT NOT NULL, summary TEXT NOT NULL,
            url TEXT NOT NULL, source_domain TEXT NOT NULL, published_at TEXT NOT NULL,
            collected_at TEXT NOT NULL, symbols_json TEXT NOT NULL,
            sentiment TEXT NOT NULL, impact TEXT NOT NULL,
            event_category TEXT NOT NULL DEFAULT 'GENERAL',
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED_FEED',
            market_reaction_status TEXT NOT NULL DEFAULT 'NOT_ASSESSED',
            raw_feed_url TEXT NOT NULL
        )""")
        columns = {row[1] for row in con.execute("PRAGMA table_info(market_news_events)")}
        if "event_category" not in columns:
            con.execute("ALTER TABLE market_news_events ADD COLUMN event_category TEXT NOT NULL DEFAULT 'GENERAL'")
        con.execute("CREATE INDEX IF NOT EXISTS idx_market_news_category ON market_news_events(event_category)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_market_news_published ON market_news_events(published_at)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_market_news_domain ON market_news_events(source_domain)")


def store_events(events: list[dict], *, db_path: str | Path = DEFAULT_DB_PATH) -> int:
    initialize_store(db_path)
    inserted = 0
    with sqlite3.connect(db_path) as con:
        for event in events:
            canonical = event["url"].strip()
            event_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            classification = classify_event(event["title"], event.get("summary", ""), event.get("source_domain", ""))
            cursor = con.execute("""INSERT OR IGNORE INTO market_news_events
                (event_id,title,summary,url,source_domain,published_at,collected_at,symbols_json,sentiment,impact,event_category,verification_status,market_reaction_status,raw_feed_url)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                event_id, event["title"], event.get("summary", ""), canonical,
                event.get("source_domain", ""), event["published_at"],
                datetime.now(timezone.utc).isoformat(),
                json.dumps(event.get("symbols", [])), classification["sentiment"],
                classification["impact"], classification["event_category"],
                "UNVERIFIED_FEED", "NOT_ASSESSED", event.get("feed_url", ""),
            ))
            if cursor.rowcount > 0:
                inserted += cursor.rowcount
            else:
                # A feed item may already exist from an earlier collector run
                # with an unsupported publication date or older classification.
                # Refresh feed-derived fields while preserving any independent
                # verification and market-reaction annotations.
                con.execute("""UPDATE market_news_events SET
                    title = ?, summary = ?, source_domain = ?,
                    published_at = CASE
                        WHEN ? <> '' THEN ?
                        ELSE published_at
                    END,
                    symbols_json = ?, sentiment = ?, impact = ?, event_category = ?,
                    raw_feed_url = ? WHERE event_id = ?""", (
                    event["title"], event.get("summary", ""),
                    event.get("source_domain", ""),
                    event.get("published_at", ""), event.get("published_at", ""),
                    json.dumps(event.get("symbols", [])),
                    classification["sentiment"], classification["impact"],
                    classification["event_category"], event.get("feed_url", ""), event_id,
                ))
    return inserted


def collect_once(*, feeds: list[str] | None = None, symbol_aliases: dict[str, list[str]] | None = None,
                 db_path: str | Path = DEFAULT_DB_PATH, timeout_seconds: int = 12,
                 fetcher=None) -> dict:
    selected = configured_feeds() if feeds is None else configured_feeds(";".join(feeds))
    initialize_store(db_path)
    inserted = fetched = failed = 0
    mapped_articles = 0
    mapped_symbols: set[str] = set()
    errors = []
    for feed_url in selected:
        try:
            if fetcher is None:
                request = urllib.request.Request(feed_url, headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"})
                tls_context = ssl.create_default_context(cafile=certifi.where())
                with urllib.request.urlopen(
                    request, timeout=timeout_seconds, context=tls_context
                ) as response:
                    payload = response.read(MAX_FEED_BYTES + 1)
            else:
                payload = fetcher(feed_url)
            items = parse_feed(payload, feed_url)
            for item in items:
                item["feed_url"] = feed_url
                # Only the headline establishes issuer identity. Feed summaries often contain
                # boilerplate or incidental references to other institutions.
                item["symbols"] = map_symbols(item["title"], symbol_aliases)
                if item["symbols"]:
                    mapped_articles += 1
                    mapped_symbols.update(item["symbols"])
            fetched += len(items)
            inserted += store_events(items, db_path=db_path)
        except Exception as exc:
            failed += 1
            errors.append({"feed": feed_url, "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
    return {"status": ("NOT_CONFIGURED" if not selected else ("COMPLETED" if not failed else ("PARTIAL" if fetched or inserted else "FAILED"))),
            "feeds_configured": len(selected), "items_fetched": fetched,
            "events_inserted": inserted, "feeds_failed": failed,
            "errors": errors, "articles_with_symbol_matches": mapped_articles,
            "articles_without_symbol_matches": max(0, fetched - mapped_articles),
            "symbols_matched": sorted(mapped_symbols),
            "research_only": True, "execution_performed": False,
            "broker_orders_placed": 0}


def list_recent_events(*, db_path: str | Path = DEFAULT_DB_PATH,
                       max_age_hours: int = 168, limit: int = 100,
                       source_domain: str | None = None,
                       event_category: str | None = None,
                       now: datetime | None = None) -> list[dict]:
    """List recent feed events for the dashboard, including unmapped articles."""
    if max_age_hours < 1 or limit < 1:
        raise ValueError("max_age_hours and limit must be positive.")
    initialize_store(db_path)
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(hours=max_age_hours)
    clauses = ["published_at >= ?"]
    values: list[object] = [cutoff.isoformat()]
    if source_domain:
        clauses.append("source_domain = ?")
        values.append(str(source_domain).strip().lower())
    if event_category:
        clauses.append("event_category = ?")
        values.append(str(event_category).strip().upper())
    try:
        with sqlite3.connect(db_path) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT * FROM market_news_events WHERE "
                + " AND ".join(clauses)
                + " ORDER BY published_at DESC LIMIT ?",
                [*values, limit],
            ).fetchall()
    except sqlite3.OperationalError:
        return []
    output = []
    for row in rows:
        item = dict(row)
        try:
            item["symbols"] = json.loads(item.get("symbols_json") or "[]")
        except (TypeError, ValueError):
            item["symbols"] = []
        item.update({"research_only": True, "execution_authority": False})
        output.append(item)
    return output


def get_recent_events(symbols: list[str], *, db_path: str | Path = DEFAULT_DB_PATH,
                      max_age_hours: int = 72, limit: int = 30, now: datetime | None = None) -> list[dict]:
    if max_age_hours < 1 or limit < 1:
        raise ValueError("max_age_hours and limit must be positive.")
    if not symbols:
        return []
    initialize_store(db_path)
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(hours=max_age_hours)
    wanted = {str(s).upper() for s in symbols}
    try:
        with sqlite3.connect(db_path) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute("SELECT * FROM market_news_events WHERE published_at >= ? ORDER BY published_at DESC LIMIT ?", (cutoff.isoformat(), limit * 10)).fetchall()
    except sqlite3.OperationalError:
        return []
    output = []
    for row in rows:
        matched = sorted(wanted.intersection(json.loads(row["symbols_json"])))
        if matched:
            output.append({**dict(row), "symbols": matched, "research_only": True, "execution_authority": False})
        if len(output) >= limit:
            break
    return output


def build_candidate_news_context(
    symbols: list[str],
    *,
    max_age_hours: int = 72,
    limit: int = 100,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict:
    """Build a bounded, exact-symbol news overlay for cash/F&O AI candidate review."""
    normalized = sorted({str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()})
    events = get_recent_events(
        normalized, db_path=db_path, max_age_hours=max_age_hours, limit=limit
    ) if normalized else []
    return {
        "status": "AVAILABLE" if events else "NO_MATCHING_FRESH_EVENTS",
        "symbols_checked": normalized,
        "lookback_hours": max_age_hours,
        "events": events,
        "interpretation_rules": [
            "Every UNVERIFIED_FEED item is an unverified lead, never a confirmed fact.",
            "Use source, publication timestamp, headline and summary as supplied; do not invent missing details.",
            "A deterministic category or sentiment label is not a verified measure of price impact.",
            "Negative, mixed or severe items may reduce conviction or disqualify a candidate; positive headlines never override technical, liquidity or risk checks.",
            "Priced-in status and market reaction are unknown unless independently measured.",
            "News is research context only; it cannot create signals, set prices/stops/targets, approve proposals or execute orders.",
        ],
        "research_only": True,
        "execution_authority": False,
    }


def run_worker(*, interval_seconds: int = 300, once: bool = False, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int) or not 60 <= interval_seconds <= 3600:
        raise ValueError("News collection interval must be between 60 and 3600 seconds.")
    from paper_trading.monitor_worker import _ProcessLock
    lock_path = Path(db_path).with_suffix(Path(db_path).suffix + ".news.lock")
    with _ProcessLock(lock_path):
        while True:
            # Re-read the refreshed NSE instrument master and explicit aliases
            # on every cycle so metadata changes apply without restarting.
            combined_aliases = load_configured_symbol_aliases()
            result = collect_once(symbol_aliases=combined_aliases, db_path=db_path)
            print(
                f"[news] {result['status']} feeds={result['feeds_configured']} "
                f"fetched={result['items_fetched']} inserted={result['events_inserted']} "
                f"mapped={result['articles_with_symbol_matches']} "
                f"unmapped={result['articles_without_symbol_matches']} "
                f"failed={result['feeds_failed']}", flush=True
            )
            for error in result["errors"]:
                print(f"[news] feed error: {error['error']}", flush=True)
            if once:
                return
            time.sleep(interval_seconds)
