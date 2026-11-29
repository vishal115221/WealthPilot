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
NEGATIVE_TERMS = ("penalty", "ban", "default", "downgrade", "profit falls", "loss widens", "earnings miss", "resignation", "resigns", "fraud investigation", "accounting fraud", "market manipulation", "regulatory action", "order cancelled", "cancellation", "debt stress")
# Reserve HIGH for events with plausible severe solvency, integrity or market-access
# consequences. Regulator names, routine results, deals and ordinary order wins
# are not inherently high impact.
HIGH_IMPACT_TERMS = (
    "insolvency", "bankruptcy", "payment default", "loan default",
    "fraud", "accounting fraud", "market manipulation", "trading suspension",
    "winding up", "wilful defaulter", "ponzi scheme", "license cancelled",
    "licence cancelled", "license cancellation", "licence cancellation",
)


def configured_feeds(value: str | None = None) -> list[str]:
    raw = os.getenv("WEALTHPILOT_NEWS_FEEDS", "") if value is None else value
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
    return " ".join("".join(element.itertext()).split())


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


def classify_event(title: str, summary: str = "") -> dict:
    # Headlines express the event being announced. Long RBI/SEBI summaries
    # often contain tables, boilerplate and contextual words (e.g. "bank")
    # that should not independently determine sentiment or impact.
    headline = _normalized_news_text(title)
    positive = [term for term in POSITIVE_TERMS if _has_phrase(headline, term)]
    negative = [term for term in NEGATIVE_TERMS if _has_phrase(headline, term)]
    sentiment = "MIXED" if positive and negative else ("POSITIVE" if positive else ("NEGATIVE" if negative else "NEUTRAL"))
    severe_event = any(_has_phrase(headline, term) for term in HIGH_IMPACT_TERMS)
    impact = "HIGH" if severe_event else ("MEDIUM" if positive or negative else "LOW")
    return {"sentiment": sentiment, "impact": impact, "matched_positive_terms": positive, "matched_negative_terms": negative}


def map_symbols(text: str, symbol_aliases: dict[str, list[str]] | None = None) -> list[str]:
    """Match company aliases case-insensitively; require uppercase for ticker tokens.

    Many NSE tickers are ordinary English words (for example RELIANCE), so a
    case-insensitive ticker match creates false positives in normal prose.
    """
    aliases = symbol_aliases or {}
    normalized = f" {re.sub(r'[^A-Z0-9]+', ' ', text.upper())} "
    found = set()
    for symbol, names in aliases.items():
        ticker = str(symbol).strip().upper()
        # A ticker is considered explicit only when written in uppercase.
        ticker_pattern = re.compile(
            rf"(?<![A-Za-z0-9]){re.escape(ticker)}(?![A-Za-z0-9])"
        )
        ticker_match = bool(ticker and ticker_pattern.search(text))
        alias_match = False
        for name in names or []:
            token = re.sub(r"[^A-Z0-9]+", " ", str(name).upper()).strip()
            if token and f" {token} " in normalized:
                alias_match = True
                break
        if ticker_match or alias_match:
            found.add(ticker)
    return sorted(found)


def initialize_store(db_path: str | Path = DEFAULT_DB_PATH) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as con:
        con.execute("""CREATE TABLE IF NOT EXISTS market_news_events (
            event_id TEXT PRIMARY KEY, title TEXT NOT NULL, summary TEXT NOT NULL,
            url TEXT NOT NULL, source_domain TEXT NOT NULL, published_at TEXT NOT NULL,
            collected_at TEXT NOT NULL, symbols_json TEXT NOT NULL,
            sentiment TEXT NOT NULL, impact TEXT NOT NULL,
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED_FEED',
            market_reaction_status TEXT NOT NULL DEFAULT 'NOT_ASSESSED',
            raw_feed_url TEXT NOT NULL
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_market_news_published ON market_news_events(published_at)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_market_news_domain ON market_news_events(source_domain)")


def store_events(events: list[dict], *, db_path: str | Path = DEFAULT_DB_PATH) -> int:
    initialize_store(db_path)
    inserted = 0
    with sqlite3.connect(db_path) as con:
        for event in events:
            canonical = event["url"].strip()
            event_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            classification = classify_event(event["title"], event.get("summary", ""))
            cursor = con.execute("""INSERT OR IGNORE INTO market_news_events
                (event_id,title,summary,url,source_domain,published_at,collected_at,symbols_json,sentiment,impact,verification_status,market_reaction_status,raw_feed_url)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                event_id, event["title"], event.get("summary", ""), canonical,
                event.get("source_domain", ""), event["published_at"],
                datetime.now(timezone.utc).isoformat(),
                json.dumps(event.get("symbols", [])), classification["sentiment"],
                classification["impact"], "UNVERIFIED_FEED", "NOT_ASSESSED",
                event.get("feed_url", ""),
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
                    symbols_json = ?, sentiment = ?, impact = ?, raw_feed_url = ?
                    WHERE event_id = ?""", (
                    event["title"], event.get("summary", ""),
                    event.get("source_domain", ""),
                    event.get("published_at", ""), event.get("published_at", ""),
                    json.dumps(event.get("symbols", [])),
                    classification["sentiment"], classification["impact"],
                    event.get("feed_url", ""), event_id,
                ))
    return inserted


def collect_once(*, feeds: list[str] | None = None, symbol_aliases: dict[str, list[str]] | None = None,
                 db_path: str | Path = DEFAULT_DB_PATH, timeout_seconds: int = 12,
                 fetcher=None) -> dict:
    selected = configured_feeds() if feeds is None else configured_feeds(";".join(feeds))
    initialize_store(db_path)
    inserted = fetched = failed = 0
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
                item["symbols"] = map_symbols(item["title"] + " " + item["summary"], symbol_aliases)
            fetched += len(items)
            inserted += store_events(items, db_path=db_path)
        except Exception as exc:
            failed += 1
            errors.append({"feed": feed_url, "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
    return {"status": ("NOT_CONFIGURED" if not selected else ("COMPLETED" if not failed else ("PARTIAL" if fetched or inserted else "FAILED"))),
            "feeds_configured": len(selected), "items_fetched": fetched,
            "events_inserted": inserted, "feeds_failed": failed,
            "errors": errors, "research_only": True, "execution_performed": False,
            "broker_orders_placed": 0}


def get_recent_events(symbols: list[str], *, db_path: str | Path = DEFAULT_DB_PATH,
                      max_age_hours: int = 72, limit: int = 30, now: datetime | None = None) -> list[dict]:
    if max_age_hours < 1 or limit < 1:
        raise ValueError("max_age_hours and limit must be positive.")
    if not symbols:
        return []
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


def run_worker(*, interval_seconds: int = 300, once: bool = False, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int) or not 60 <= interval_seconds <= 3600:
        raise ValueError("News collection interval must be between 60 and 3600 seconds.")
    from paper_trading.monitor_worker import _ProcessLock
    lock_path = Path(db_path).with_suffix(Path(db_path).suffix + ".news.lock")
    aliases_raw = os.getenv("WEALTHPILOT_NEWS_SYMBOL_ALIASES", "{}")
    try:
        aliases = json.loads(aliases_raw)
        if not isinstance(aliases, dict):
            raise ValueError("Symbol aliases must be a JSON object.")
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("WEALTHPILOT_NEWS_SYMBOL_ALIASES must be a JSON object.") from exc
    with _ProcessLock(lock_path):
        while True:
            result = collect_once(symbol_aliases=aliases, db_path=db_path)
            print(f"[news] {result['status']} feeds={result['feeds_configured']} fetched={result['items_fetched']} inserted={result['events_inserted']} failed={result['feeds_failed']}", flush=True)
            for error in result["errors"]:
                print(f"[news] feed error: {error['error']}", flush=True)
            if once:
                return
            time.sleep(interval_seconds)
