"""Read-only audit of persisted news-to-issuer mappings.

Run with: python -m news_intelligence.mapping_audit
The audit compares stored symbols with the current deterministic headline matcher.
It never modifies the news database and does not claim that an alias match is
independent verification of the underlying news event.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from news_intelligence.service import (
    DEFAULT_DB_PATH,
    load_configured_symbol_aliases,
    map_symbols,
)


def _readonly_connection(path: str | Path) -> sqlite3.Connection:
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def audit_symbol_mappings(
    *,
    news_db_path: str | Path = DEFAULT_DB_PATH,
    instrument_db_path: str | Path = Path("data/instruments.db"),
    aliases_json: str | None = None,
    sample_limit: int = 100,
) -> dict:
    """Compare every stored mapping with a fresh headline-only remap."""
    if isinstance(sample_limit, bool) or not isinstance(sample_limit, int) or sample_limit < 1:
        raise ValueError("sample_limit must be a positive integer.")

    aliases = load_configured_symbol_aliases(
        instrument_db_path=instrument_db_path,
        aliases_json=aliases_json,
    )
    with _readonly_connection(news_db_path) as connection:
        rows = connection.execute(
            "SELECT event_id, title, source_domain, symbols_json "
            "FROM market_news_events ORDER BY published_at DESC, event_id"
        ).fetchall()

    stored_mapped = 0
    recomputed_mapped = 0
    mismatch_count = 0
    false_positive_count = 0
    missed_mapping_count = 0
    mismatch_samples = []

    for row in rows:
        try:
            stored = sorted({
                str(symbol).strip().upper()
                for symbol in json.loads(row["symbols_json"] or "[]")
                if str(symbol).strip()
            })
        except (TypeError, ValueError, json.JSONDecodeError):
            stored = []
        recomputed = map_symbols(row["title"], aliases)
        stored_mapped += bool(stored)
        recomputed_mapped += bool(recomputed)
        false_positive = sorted(set(stored) - set(recomputed))
        missed = sorted(set(recomputed) - set(stored))
        if stored != recomputed:
            mismatch_count += 1
            false_positive_count += len(false_positive)
            missed_mapping_count += len(missed)
            if len(mismatch_samples) < sample_limit:
                mismatch_samples.append({
                    "event_id": row["event_id"],
                    "title": row["title"],
                    "source_domain": row["source_domain"],
                    "stored_symbols": stored,
                    "current_headline_matches": recomputed,
                    "stored_only_symbols": false_positive,
                    "newly_detected_symbols": missed,
                })

    total = len(rows)
    return {
        "status": "COMPLETED",
        "read_only": True,
        "independent_news_verification": False,
        "events_audited": total,
        "instrument_alias_symbols": len(aliases),
        "stored_events_with_symbols": stored_mapped,
        "events_with_current_headline_matches": recomputed_mapped,
        "mapping_mismatch_events": mismatch_count,
        "stored_only_symbol_mappings": false_positive_count,
        "newly_detected_symbol_mappings": missed_mapping_count,
        "mismatch_samples_truncated": mismatch_count > len(mismatch_samples),
        "mismatch_samples": mismatch_samples,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit WealthPilot news issuer mappings (read-only).")
    parser.add_argument("--news-db", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--instruments-db", default="data/instruments.db")
    parser.add_argument("--sample-limit", type=int, default=100)
    args = parser.parse_args()
    try:
        report = audit_symbol_mappings(
            news_db_path=args.news_db,
            instrument_db_path=args.instruments_db,
            sample_limit=args.sample_limit,
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
