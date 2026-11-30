from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from news_intelligence.service import (
    build_candidate_news_context, classify_event, collect_once, configured_feeds,
    get_recent_events, list_recent_events, load_configured_symbol_aliases,
    load_verified_symbol_aliases, map_symbols,
    parse_feed, store_events,
)

RSS = b'''<?xml version="1.0"?><rss version="2.0"><channel><item><title>RELIANCE wins major order</title><description>Contract win announced</description><link>https://example.test/story/1</link><pubDate>Sat, 28 Nov 2026 10:00:00 GMT</pubDate></item></channel></rss>'''


def test_default_feed_set_includes_exchange_and_regulator_sources(monkeypatch):
    monkeypatch.delenv("WEALTHPILOT_NEWS_FEEDS", raising=False)
    feeds = configured_feeds()
    assert any("nseindia" in feed for feed in feeds)
    assert any("bseindia" in feed for feed in feeds)
    assert any("sebi.gov.in" in feed for feed in feeds)
    assert any("rbi.org.in" in feed for feed in feeds)


def test_configured_feeds_validates_and_deduplicates():
    assert configured_feeds("https://a.test/rss;https://a.test/rss") == ["https://a.test/rss"]
    with pytest.raises(ValueError):
        configured_feeds("file:///etc/passwd")


def test_parse_feed_reads_rss_and_atom_link():
    rows = parse_feed(RSS, "https://example.test/rss")
    assert rows[0]["title"] == "RELIANCE wins major order"
    assert rows[0]["source_domain"] == "example.test"
    atom = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>TCS update</title><link href="https://example.test/tcs"/><updated>2026-11-28T10:00:00Z</updated></entry></feed>'''
    assert parse_feed(atom, "https://example.test/atom")[0]["url"].endswith("/tcs")


def test_parse_feed_rejects_oversized_payload():
    with pytest.raises(ValueError):
        parse_feed(b"x" * 2_000_001, "https://example.test/rss")


def test_event_classifier_marks_mixed_headlines_as_mixed():
    result = classify_event("Profit rises but fraud investigation begins")
    assert result["sentiment"] == "MIXED"
    assert result["impact"] == "HIGH"


def test_symbol_mapping_requires_exact_tokens_and_aliases():
    assert map_symbols("Reliance Industries wins order", {"RELIANCE": ["Reliance Industries"], "TCS": ["Tata Consultancy Services"]}) == ["RELIANCE"]
    assert map_symbols("Reliance on growth is improving", {"RELIANCE": ["Reliance Industries"]}) == []
    assert map_symbols("RELIANCE announces a new project", {"RELIANCE": ["Reliance Industries"]}) == ["RELIANCE"]


def test_collect_once_deduplicates_and_persists_symbol_context(tmp_path):
    db = tmp_path / "news.sqlite3"
    fetcher = lambda url: RSS
    first = collect_once(feeds=["https://example.test/rss"], symbol_aliases={"RELIANCE": ["Reliance"]}, db_path=db, fetcher=fetcher)
    second = collect_once(feeds=["https://example.test/rss"], symbol_aliases={"RELIANCE": ["Reliance"]}, db_path=db, fetcher=fetcher)
    assert first["events_inserted"] == 1
    assert second["events_inserted"] == 0
    events = get_recent_events(["RELIANCE"], db_path=db, max_age_hours=24 * 3650)
    assert len(events) == 1
    assert events[0]["verification_status"] == "UNVERIFIED_FEED"
    assert events[0]["execution_authority"] is False


def test_company_alias_matching_normalizes_limited_and_private_suffixes():
    assert map_symbols(
        "Infosys Ltd. wins a major contract",
        {"INFY": ["Infosys Limited"]},
    ) == ["INFY"]
    assert map_symbols(
        "ABC Private Limited announces expansion",
        {"ABC": ["ABC Pvt. Ltd."]},
    ) == ["ABC"]


def test_company_alias_matching_still_requires_full_phrase_boundaries():
    aliases = {"INFY": ["Infosys Limited"]}
    assert map_symbols("Infosys Limited wins order", aliases) == ["INFY"]
    assert map_symbols("Infosystem Limited wins order", aliases) == []


def test_reserve_bank_of_india_name_does_not_match_bank_of_india_company_alias():
    aliases = {"BANKINDIA": ["Bank of India"]}
    assert map_symbols(
        "Reserve Bank of India publishes weekly statistical supplement",
        aliases,
    ) == []
    assert map_symbols(
        "RBI imposes restrictions on Bank of India",
        aliases,
    ) == ["BANKINDIA"]


def test_collect_once_does_not_map_company_mentioned_only_in_regulator_summary(tmp_path):
    db = tmp_path / "news.sqlite3"
    xml = b'''<?xml version="1.0"?><rss><channel><item>
        <title>RBI announces routine banking directions</title>
        <description>Background references Bank of India among several institutions.</description>
        <link>https://rbi.org.in/press/boi-incidental</link>
        <pubDate>Sat, 28 Nov 2026 10:00:00 GMT</pubDate>
    </item></channel></rss>'''
    result = collect_once(
        feeds=["https://rbi.org.in/pressreleases_rss.xml"],
        symbol_aliases={"BANKINDIA": ["Bank of India"]},
        db_path=db,
        fetcher=lambda _: xml,
    )
    assert result["events_inserted"] == 1
    assert result["articles_with_symbol_matches"] == 0
    assert get_recent_events(["BANKINDIA"], db_path=db, max_age_hours=24 * 3650) == []


def test_collect_once_maps_company_explicitly_named_in_regulator_headline(tmp_path):
    db = tmp_path / "news.sqlite3"
    xml = b'''<?xml version="1.0"?><rss><channel><item>
        <title>RBI imposes restrictions on Bank of India</title>
        <description>Regulatory announcement.</description>
        <link>https://rbi.org.in/press/boi-restrictions</link>
        <pubDate>Sat, 28 Nov 2026 10:00:00 GMT</pubDate>
    </item></channel></rss>'''
    collect_once(
        feeds=["https://rbi.org.in/pressreleases_rss.xml"],
        symbol_aliases={"BANKINDIA": ["Bank of India"]},
        db_path=db,
        fetcher=lambda _: xml,
    )
    events = get_recent_events(["BANKINDIA"], db_path=db, max_age_hours=24 * 3650)
    assert len(events) == 1
    assert events[0]["symbols"] == ["BANKINDIA"]


def test_mapping_audit_reports_false_positive_and_missed_mappings_read_only(tmp_path):
    from news_intelligence.mapping_audit import audit_symbol_mappings

    db = tmp_path / "news.sqlite3"
    now = datetime.now(timezone.utc).isoformat()
    store_events([
        {
            "title": "Infosys Ltd. wins a major contract",
            "summary": "",
            "url": "https://example.test/infosys",
            "source_domain": "example.test",
            "published_at": now,
            "symbols": ["TCS"],
            "feed_url": "https://example.test/rss",
        },
        {
            "title": "TCS announces expansion",
            "summary": "",
            "url": "https://example.test/tcs",
            "source_domain": "example.test",
            "published_at": now,
            "symbols": ["TCS"],
            "feed_url": "https://example.test/rss",
        },
    ], db_path=db)

    report = audit_symbol_mappings(
        news_db_path=db,
        instrument_db_path=tmp_path / "missing-instruments.db",
        aliases_json='{"INFY": ["Infosys Limited"], "TCS": ["Tata Consultancy Services"]}',
    )

    assert report["read_only"] is True
    assert report["events_audited"] == 2
    assert report["mapping_mismatch_events"] == 1
    assert report["stored_only_symbol_mappings"] == 1
    assert report["newly_detected_symbol_mappings"] == 1
    assert report["mismatch_samples"][0]["stored_only_symbols"] == ["TCS"]
    assert report["mismatch_samples"][0]["newly_detected_symbols"] == ["INFY"]


def test_candidate_news_context_is_exact_symbol_bounded_and_research_only(tmp_path):
    db = tmp_path / "news.sqlite3"
    now = datetime.now(timezone.utc)
    store_events([{
        "title": "Infosys wins a major contract",
        "summary": "Company filing",
        "url": "https://example.test/infosys-order",
        "source_domain": "example.test",
        "published_at": now.isoformat(),
        "symbols": ["INFY"],
        "feed_url": "https://example.test/rss",
    }], db_path=db)

    context = build_candidate_news_context(
        ["INFY", "TCS"], db_path=db, max_age_hours=72
    )
    assert context["status"] == "AVAILABLE"
    assert context["symbols_checked"] == ["INFY", "TCS"]
    assert len(context["events"]) == 1
    assert context["events"][0]["symbols"] == ["INFY"]
    assert context["events"][0]["verification_status"] == "UNVERIFIED_FEED"
    assert context["research_only"] is True
    assert context["execution_authority"] is False


def test_empty_or_unmapped_symbols_do_not_return_news(tmp_path):
    db = tmp_path / "news.sqlite3"
    collect_once(feeds=["https://example.test/rss"], symbol_aliases={}, db_path=db, fetcher=lambda _: RSS)
    assert get_recent_events(["TCS"], db_path=db, max_age_hours=24 * 3650) == []


def test_missing_publication_date_is_not_made_fresh():
    parsed = parse_feed(
        b'<rss><channel><item><title>RELIANCE update</title><link>https://example.test/no-date</link></item></channel></rss>',
        "https://example.test/rss",
    )
    assert parsed[0]["published_at"] == ""


def test_invalid_publication_date_is_not_made_fresh():
    parsed = parse_feed(
        b'<rss><channel><item><title>RELIANCE update</title><link>https://example.test/bad-date</link><pubDate>not-a-date</pubDate></item></channel></rss>',
        "https://example.test/rss",
    )
    assert parsed[0]["published_at"] == ""



def test_parse_feed_supports_sebi_pubdate_with_comma_and_offset():
    xml = b'''<rss><channel><item>
        <title>SEBI circular</title>
        <link>https://www.sebi.gov.in/example</link>
        <pubDate>27 Nov, 2026 +0530</pubDate>
    </item></channel></rss>'''
    parsed = parse_feed(xml, "https://www.sebi.gov.in/sebirss.xml")
    assert parsed[0]["published_at"] == "2026-11-26T18:30:00+00:00"


def test_parse_feed_supports_sebi_pubdate_with_time_and_offset():
    xml = b'''<rss><channel><item>
        <title>SEBI circular</title>
        <link>https://www.sebi.gov.in/example-time</link>
        <pubDate>27 Nov, 2026 09:15:00 +0530</pubDate>
    </item></channel></rss>'''
    parsed = parse_feed(xml, "https://www.sebi.gov.in/sebirss.xml")
    assert parsed[0]["published_at"] == "2026-11-27T03:45:00+00:00"


def test_routine_regulator_and_corporate_announcements_are_not_auto_high_impact():
    assert classify_event("SEBI issues routine clarification")["impact"] == "LOW"
    assert classify_event("Company announces quarterly results")["impact"] == "LOW"
    assert classify_event("Company wins a major contract")["impact"] == "MEDIUM"
    assert classify_event("Company announces acquisition")["impact"] == "MEDIUM"


def test_severe_events_remain_high_impact():
    assert classify_event("Company faces insolvency proceedings")["impact"] == "HIGH"
    assert classify_event("Accounting fraud investigation begins")["impact"] == "HIGH"


def test_duplicate_feed_item_refreshes_date_and_classification_without_overwriting_review(tmp_path):
    db = tmp_path / "news.sqlite3"
    url = "https://www.sebi.gov.in/recovery/example"
    event = {
        "title": "SEBI issues routine clarification",
        "summary": "",
        "url": url,
        "source_domain": "www.sebi.gov.in",
        "published_at": "",
        "symbols": [],
        "feed_url": "https://www.sebi.gov.in/sebirss.xml",
    }
    assert store_events([event], db_path=db) == 1

    with sqlite3.connect(db) as con:
        con.execute("""
            UPDATE market_news_events
            SET impact = 'HIGH', verification_status = 'VERIFIED',
                market_reaction_status = 'CONFIRMED'
        """)

    refreshed = {**event, "published_at": "2026-11-27T18:30:00+00:00"}
    assert store_events([refreshed], db_path=db) == 0

    with sqlite3.connect(db) as con:
        row = con.execute("""
            SELECT published_at, impact, verification_status,
                   market_reaction_status
            FROM market_news_events WHERE url = ?
        """, (url,)).fetchone()

    assert row == (
        "2026-11-27T18:30:00+00:00", "LOW", "VERIFIED", "CONFIRMED"
    )


def test_classifier_uses_headline_boundaries_not_summary_html_boilerplate():
    result = classify_event(
        "RBI to conduct Overnight Variable Rate Repo auction",
        "<table><tr><td>bank liquidity and statistical loss data</td></tr></table>",
    )
    assert result["sentiment"] == "NEUTRAL"
    assert result["impact"] == "LOW"
    assert result["matched_negative_terms"] == []


def test_rbi_money_mule_prevention_directions_are_not_classified_as_negative():
    result = classify_event(
        "RBI Issues Amendment Directions on Suspected Money Mule Accounts "
        "to Prevent Cyber-enabled Financial Frauds"
    )
    assert result["sentiment"] == "NEUTRAL"
    assert result["impact"] == "LOW"


def test_negative_phrase_does_not_match_inside_bank_word():
    result = classify_event(
        "RBI announces support for banks",
        "The banking system remains stable.",
    )
    assert result["sentiment"] == "NEUTRAL"
    assert result["impact"] == "LOW"


def test_explicit_negative_headline_remains_negative_and_medium():
    result = classify_event("Company reports earnings miss")
    assert result["sentiment"] == "NEGATIVE"
    assert result["impact"] == "MEDIUM"


def test_severe_fraud_headline_remains_high_impact():
    result = classify_event("Company accounting fraud investigation begins")
    assert result["sentiment"] == "NEGATIVE"
    assert result["impact"] == "HIGH"



def test_event_categories_distinguish_regulatory_legal_market_and_sector_events():
    assert classify_event(
        "RBI Issues Amendment Directions on suspected money mule accounts",
        source_domain="rbi.org.in",
    )["event_category"] == "REGULATORY"
    assert classify_event(
        "RBI to conduct Overnight Variable Rate Repo auction",
        source_domain="rbi.org.in",
    )["event_category"] == "MARKET_OPERATIONS"
    assert classify_event(
        "Thirty First Meeting to Review Flow of Credit to MSME Sector",
        source_domain="rbi.org.in",
    )["event_category"] == "SECTOR_DEVELOPMENT"
    assert classify_event(
        "Completion of Recovery Certificate No. 123",
        source_domain="www.sebi.gov.in",
    )["event_category"] == "LEGAL_LITIGATION"
    assert classify_event("Company announces dividend")["event_category"] == "CORPORATE_ACTION"


def test_news_store_adds_event_category_to_existing_schema(tmp_path):
    db = tmp_path / "legacy-news.sqlite3"
    with sqlite3.connect(db) as con:
        con.execute("""CREATE TABLE market_news_events (
            event_id TEXT PRIMARY KEY, title TEXT NOT NULL, summary TEXT NOT NULL,
            url TEXT NOT NULL, source_domain TEXT NOT NULL, published_at TEXT NOT NULL,
            collected_at TEXT NOT NULL, symbols_json TEXT NOT NULL,
            sentiment TEXT NOT NULL, impact TEXT NOT NULL,
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED_FEED',
            market_reaction_status TEXT NOT NULL DEFAULT 'NOT_ASSESSED',
            raw_feed_url TEXT NOT NULL
        )""")
    from news_intelligence.service import initialize_store
    initialize_store(db)
    with sqlite3.connect(db) as con:
        columns = {row[1] for row in con.execute("PRAGMA table_info(market_news_events)")}
    assert "event_category" in columns


def test_zerodha_instrument_master_company_names_are_used_for_news_mapping(tmp_path):
    from decimal import Decimal
    from instruments import AssetClass, Instrument, InstrumentStore, InstrumentType, Market

    instrument_db = tmp_path / "instruments.db"
    store = InstrumentStore(instrument_db)
    store.save(Instrument(
        instrument_id="INFY-NSE-CASH",
        symbol="INFY",
        market=Market.INDIA,
        exchange="NSE",
        segment="CASH",
        asset_class=AssetClass.EQUITY,
        instrument_type=InstrumentType.SPOT,
        currency="INR",
        timezone="Asia/Kolkata",
        tick_size=Decimal("0.05"),
        provider_symbol="INFY",
        provider_token="408065",
        company_name="Infosys Limited",
    ))

    aliases = load_verified_symbol_aliases(instrument_db)
    assert aliases == {"INFY": ["Infosys Limited"]}
    assert map_symbols("Infosys Limited wins a major contract", aliases) == ["INFY"]


def test_inactive_or_non_nse_company_metadata_is_not_used_for_news_mapping(tmp_path):
    from decimal import Decimal
    from instruments import AssetClass, Instrument, InstrumentStore, InstrumentType, Market

    instrument_db = tmp_path / "instruments.db"
    store = InstrumentStore(instrument_db)
    store.save_many([
        Instrument(
            instrument_id="INFY-NSE-CASH", symbol="INFY", market=Market.INDIA,
            exchange="NSE", segment="CASH", asset_class=AssetClass.EQUITY,
            instrument_type=InstrumentType.SPOT, currency="INR",
            timezone="Asia/Kolkata", tick_size=Decimal("0.05"),
            company_name="Infosys Limited", active=False,
        ),
        Instrument(
            instrument_id="AAPL-NASDAQ", symbol="AAPL", market=Market.US,
            exchange="NASDAQ", segment="CASH", asset_class=AssetClass.EQUITY,
            instrument_type=InstrumentType.SPOT, currency="USD",
            timezone="America/New_York", tick_size=Decimal("0.01"),
            company_name="Apple Inc.",
        ),
    ])
    assert load_verified_symbol_aliases(instrument_db) == {}


def test_list_recent_events_includes_unmapped_events_and_category(tmp_path):
    db = tmp_path / "news.sqlite3"
    event = {
        "title": "RBI conducts Treasury Bill auction",
        "summary": "Government securities auction",
        "url": "https://rbi.org.in/press/treasury-bill",
        "source_domain": "rbi.org.in",
        "published_at": datetime(2026, 11, 29, 10, tzinfo=timezone.utc).isoformat(),
        "symbols": [],
        "feed_url": "https://rbi.org.in/pressreleases_rss.xml",
    }
    store_events([event], db_path=db)
    listed = list_recent_events(
        db_path=db, now=datetime(2026, 11, 29, 11, tzinfo=timezone.utc)
    )
    assert len(listed) == 1
    assert listed[0]["event_category"] == "MARKET_OPERATIONS"
    assert listed[0]["symbols"] == []
    assert listed[0]["execution_authority"] is False



def test_fraud_prevention_headline_is_not_misclassified_as_financial_distress():
    result = classify_event("Company launches fraud prevention platform")
    assert result["sentiment"] == "NEUTRAL"
    assert result["impact"] == "LOW"
    assert result["event_category"] == "GENERAL"


def test_fraud_allegations_remain_high_impact():
    result = classify_event("Company faces fraud allegations")
    assert result["sentiment"] == "NEGATIVE"
    assert result["impact"] == "HIGH"
    assert result["event_category"] == "FINANCIAL_DISTRESS"



def test_parse_feed_strips_embedded_html_and_decodes_entities():
    xml = b'''<rss><channel><item>
        <title>RBI bulletin</title>
        <description><![CDATA[<p>Liquidity &amp; banking update</p><table><tr><td>Government securities</td></tr></table><script>ignore()</script>]]></description>
        <link>https://rbi.org.in/bulletin</link>
        <pubDate>Sat, 28 Nov 2026 10:00:00 GMT</pubDate>
    </item></channel></rss>'''
    parsed = parse_feed(xml, "https://rbi.org.in/pressreleases_rss.xml")
    assert parsed[0]["summary"] == "Liquidity & banking update Government securities"
    assert "<table>" not in parsed[0]["summary"]
    assert "ignore()" not in parsed[0]["summary"]



def test_configured_aliases_merge_with_zerodha_company_master(tmp_path):
    from decimal import Decimal
    from instruments import AssetClass, Instrument, InstrumentStore, InstrumentType, Market

    instrument_db = tmp_path / "instruments.db"
    InstrumentStore(instrument_db).save(Instrument(
        instrument_id="INFY-NSE-CASH", symbol="INFY", market=Market.INDIA,
        exchange="NSE", segment="CASH", asset_class=AssetClass.EQUITY,
        instrument_type=InstrumentType.SPOT, currency="INR",
        timezone="Asia/Kolkata", tick_size=Decimal("0.05"),
        company_name="Infosys Limited",
    ))
    aliases = load_configured_symbol_aliases(
        instrument_db,
        aliases_json='{"INFY": ["Infosys Ltd"], "TCS": ["Tata Consultancy Services"]}',
    )
    assert aliases == {
        "INFY": ["Infosys Limited", "Infosys Ltd"],
        "TCS": ["Tata Consultancy Services"],
    }


def test_configured_aliases_reject_non_list_values():
    with pytest.raises(ValueError):
        load_configured_symbol_aliases(
            aliases_json='{"INFY": "Infosys Limited"}'
        )


def test_curated_nse_issuer_mapping_validation_matrix():
    aliases = {
        "INFY": ["Infosys Limited"],
        "TCS": ["Tata Consultancy Services"],
        "HDFCBANK": ["HDFC Bank Limited"],
        "ICICIBANK": ["ICICI Bank Limited"],
        "RELIANCE": ["Reliance Industries Limited"],
        "SBIN": ["State Bank of India"],
        "LT": ["Larsen & Toubro Limited"],
        "BHARTIARTL": ["Bharti Airtel Limited"],
        "HINDUNILVR": ["Hindustan Unilever Limited"],
        "AXISBANK": ["Axis Bank Limited"],
    }
    cases = [
        ("Infosys Ltd. wins a contract", ["INFY"]),
        ("Tata Consultancy Services announces results", ["TCS"]),
        ("HDFC Bank Limited reports earnings", ["HDFCBANK"]),
        ("ICICI Bank Ltd announces dividend", ["ICICIBANK"]),
        ("Reliance Industries Limited wins an order", ["RELIANCE"]),
        ("State Bank of India announces results", ["SBIN"]),
        ("Larsen and Toubro Limited secures contract", ["LT"]),
        ("Bharti Airtel Ltd announces expansion", ["BHARTIARTL"]),
        ("Hindustan Unilever Limited reports revenue", ["HINDUNILVR"]),
        ("Axis Bank Limited announces results", ["AXISBANK"]),
        ("Reliance on policy support improves", []),
        ("The axis of the issue remains unclear", []),
        ("State bank liquidity improves", []),
    ]
    for headline, expected in cases:
        assert map_symbols(headline, aliases) == expected, headline


def test_alias_audit_reports_catalogue_coverage_and_name_collisions_read_only(tmp_path):
    from decimal import Decimal
    from instruments import AssetClass, Instrument, InstrumentStore, InstrumentType, Market
    from news_intelligence.alias_audit import audit_instrument_aliases

    path = tmp_path / "instruments.db"
    store = InstrumentStore(path)
    def instrument(instrument_id, symbol, company_name):
        return Instrument(
            instrument_id=instrument_id, symbol=symbol, market=Market.INDIA,
            exchange="NSE", segment="CASH", asset_class=AssetClass.EQUITY,
            instrument_type=InstrumentType.SPOT, currency="INR",
            timezone="Asia/Kolkata", tick_size=Decimal("0.05"),
            company_name=company_name,
        )
    store.save_many([
        instrument("A", "AAA", "Shared Holdings Limited"),
        instrument("B", "BBB", "Shared Holdings Ltd."),
        instrument("C", "CCC", None),
    ])
    before = len(store)
    report = audit_instrument_aliases(path)
    assert report["read_only"] is True
    assert report["active_nse_cash_equity_rows"] == 3
    assert report["distinct_symbols"] == 3
    assert report["symbols_with_company_names"] == 2
    assert report["rows_missing_company_names"] == 1
    assert report["news_alias_eligible_distinct_symbols"] == 2
    assert report["unnamed_rows_excluded_from_news_aliases"] == 1
    assert report["normalized_alias_collision_count"] == 1
    assert report["alias_collisions"][0]["symbols"] == ["AAA", "BBB"]
    assert report["missing_name_samples"][0]["symbol"] == "CCC"
    assert report["missing_name_samples"][0]["provider_symbol"] is None
    assert report["missing_name_metadata_counts"] == {
        "CASH|EQUITY|SPOT|provider_symbol=missing|underlying_symbol=missing": 1
    }
    assert report["collision_symbol_pattern_counts"] == {"other_symbol_pattern": 1}
    assert report["read_only"] is True
    assert len(store) == before


def test_issuer_alias_matching_normalizes_ampersand_to_and():
    assert map_symbols(
        "Larsen and Toubro Limited secures contract",
        {"LT": ["Larsen & Toubro Limited"]},
    ) == ["LT"]


def test_ambiguous_company_alias_is_not_assigned_to_multiple_symbols():
    aliases = {
        "AAA": ["Shared Holdings Limited"],
        "BBB": ["Shared Holdings Ltd."],
    }
    assert map_symbols("Shared Holdings Limited announces results", aliases) == []
    assert map_symbols("AAA announces results", aliases) == ["AAA"]
