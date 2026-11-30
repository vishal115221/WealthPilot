"""Read-only diagnostics for issuer-name coverage in the NSE cash catalogue.

Kite NSE/EQ rows are imported as NSE cash/EQUITY/SPOT. That exchange row type
can include cash-market securities that are not ordinary operating-company
shares. The importer stores the source ``name`` as ``company_name`` only when
Kite supplies it. Missing names are therefore unresolved issuer metadata, not
proof of a broken import and never a reason to infer a company name.

Only rows with a non-empty company_name are eligible for broker-master news
issuer aliases. This audit never writes to the catalogue.

Run with: python -m news_intelligence.alias_audit
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path


def _normalize_alias(value: str) -> str:
    tokens = re.sub(r"[^A-Z0-9]+", " ", str(value).upper()).split()
    tokens = ["LTD" if token == "LIMITED" else token for token in tokens]
    tokens = ["PVT" if token == "PRIVATE" else token for token in tokens]
    return " ".join(tokens)


def _optional_column(columns: set[str], name: str) -> str:
    return name if name in columns else f"NULL AS {name}"


def _collision_pattern_category(symbols: list[str]) -> str:
    """Heuristic based only on symbol suffixes; never used for mapping decisions."""
    values = [str(symbol).upper() for symbol in symbols]
    if values and all(value.endswith(("-GS", "-SG")) for value in values):
        return "government_security_symbol_pattern"
    if values and all(value.endswith("-GB") for value in values):
        return "gold_bond_symbol_pattern"
    if any("DVR" in value or "-RE" in value for value in values):
        return "share_class_or_reissue_symbol_pattern"
    return "other_symbol_pattern"


def audit_instrument_aliases(instrument_db_path: str | Path = Path("data/instruments.db")) -> dict:
    """Inspect active NSE cash equity rows without writing to the catalogue."""
    path = Path(instrument_db_path)
    empty = {
        "status": "NOT_AVAILABLE", "read_only": True,
        "instrument_db_exists": False, "active_nse_cash_equity_rows": 0,
        "distinct_symbols": 0, "symbols_with_company_names": 0,
        "rows_missing_company_names": 0,
        "news_alias_eligible_distinct_symbols": 0,
        "unnamed_rows_excluded_from_news_aliases": 0,
        "duplicate_symbol_rows": 0,
        "missing_name_metadata_counts": {},
        "missing_name_samples": [],
        "missing_name_samples_truncated": False,
        "normalized_alias_collision_count": 0, "alias_collisions": [],
        "alias_collisions_truncated": False,
        "collision_symbol_pattern_counts": {},
    }
    if not path.exists():
        return empty

    uri = path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(instruments)")}
        if not columns:
            return {**empty, "status": "INVALID_SCHEMA", "instrument_db_exists": True}
        selected = [
            _optional_column(columns, name)
            for name in (
                "symbol", "company_name", "provider_symbol", "provider_token",
                "underlying_symbol", "segment", "asset_class", "instrument_type",
            )
        ]
        rows = connection.execute(
            "SELECT " + ", ".join(selected) + " FROM instruments "
            "WHERE market='INDIA' AND exchange='NSE' AND segment='CASH' "
            "AND asset_class='EQUITY' AND instrument_type='SPOT' AND active=1 "
            "ORDER BY symbol"
        ).fetchall()

    symbol_rows = defaultdict(list)
    alias_symbols = defaultdict(set)
    missing_rows = []
    for instrument in rows:
        symbol = str(instrument["symbol"] or "").strip().upper()
        name = str(instrument["company_name"] or "").strip()
        if symbol:
            symbol_rows[symbol].append(name)
        if symbol and name:
            normalized = _normalize_alias(name)
            if normalized:
                alias_symbols[normalized].add(symbol)
        if symbol and not name:
            missing_rows.append({
                "symbol": symbol,
                "provider_symbol": instrument["provider_symbol"],
                "provider_token_present": bool(instrument["provider_token"]),
                "underlying_symbol": instrument["underlying_symbol"],
                "segment": instrument["segment"],
                "asset_class": instrument["asset_class"],
                "instrument_type": instrument["instrument_type"],
            })

    collisions = [
        {"normalized_alias": alias, "symbols": sorted(symbols)}
        for alias, symbols in sorted(alias_symbols.items())
        if len(symbols) > 1
    ]
    collision_patterns = Counter(
        _collision_pattern_category(item["symbols"]) for item in collisions
    )
    metadata_counts = Counter(
        "|".join(str(row.get(field) or "NULL") for field in (
            "segment", "asset_class", "instrument_type"
        ))
        + "|provider_symbol=" + ("present" if row["provider_symbol"] else "missing")
        + "|underlying_symbol=" + ("present" if row["underlying_symbol"] else "missing")
        for row in missing_rows
    )
    return {
        "status": "COMPLETED", "read_only": True,
        "instrument_db_exists": True,
        "active_nse_cash_equity_rows": len(rows),
        "distinct_symbols": len(symbol_rows),
        "symbols_with_company_names": sum(any(names) for names in symbol_rows.values()),
        "rows_missing_company_names": len(missing_rows),
        "news_alias_eligible_distinct_symbols": sum(
            any(names) for names in symbol_rows.values()
        ),
        "unnamed_rows_excluded_from_news_aliases": len(missing_rows),
        "missing_name_metadata_counts": dict(sorted(metadata_counts.items())),
        "missing_name_samples": missing_rows[:50],
        "missing_name_samples_truncated": len(missing_rows) > 50,
        "duplicate_symbol_rows": sum(max(0, len(names) - 1) for names in symbol_rows.values()),
        "normalized_alias_collision_count": len(collisions),
        "alias_collisions": collisions[:100],
        "alias_collisions_truncated": len(collisions) > 100,
        "collision_symbol_pattern_counts": dict(sorted(collision_patterns.items())),
        "collision_pattern_note": (
            "Symbol-pattern categories are heuristic diagnostics only; "
            "they do not establish instrument identity or authorize alias mapping."
        ),
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Audit NSE news issuer aliases (read-only).")
    parser.add_argument("--instruments-db", default="data/instruments.db")
    args = parser.parse_args()
    print(json.dumps(audit_instrument_aliases(args.instruments_db), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
