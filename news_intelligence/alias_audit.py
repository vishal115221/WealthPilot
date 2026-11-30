"""Read-only quality diagnostics for the NSE cash-equity news alias catalogue.

Run with: python -m news_intelligence.alias_audit
This reports catalogue coverage and exact normalized-name collisions. It does not
change instruments or claim that broker-provided names are independent ground truth.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path



def _normalize_alias(value: str) -> str:
    tokens = re.sub(r"[^A-Z0-9]+", " ", str(value).upper()).split()
    tokens = ["LTD" if token == "LIMITED" else token for token in tokens]
    tokens = ["PVT" if token == "PRIVATE" else token for token in tokens]
    return " ".join(tokens)


def audit_instrument_aliases(instrument_db_path: str | Path = Path("data/instruments.db")) -> dict:
    """Inspect active NSE cash equity rows without writing to the catalogue."""
    path = Path(instrument_db_path)
    if not path.exists():
        return {
            "status": "NOT_AVAILABLE", "read_only": True,
            "instrument_db_exists": False, "active_nse_cash_equity_rows": 0,
            "distinct_symbols": 0, "symbols_with_company_names": 0,
            "rows_missing_company_names": 0, "duplicate_symbol_rows": 0,
            "normalized_alias_collision_count": 0, "alias_collisions": [],
        }

    uri = path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(instruments)")}
        if not columns:
            return {
                "status": "INVALID_SCHEMA", "read_only": True,
                "instrument_db_exists": True, "active_nse_cash_equity_rows": 0,
                "distinct_symbols": 0, "symbols_with_company_names": 0,
                "rows_missing_company_names": 0, "duplicate_symbol_rows": 0,
                "normalized_alias_collision_count": 0, "alias_collisions": [],
            }
        name_column = "company_name" if "company_name" in columns else "NULL AS company_name"
        rows = connection.execute(
            "SELECT symbol, " + name_column + " FROM instruments "
            "WHERE market='INDIA' AND exchange='NSE' AND segment='CASH' "
            "AND asset_class='EQUITY' AND instrument_type='SPOT' AND active=1"
        ).fetchall()

    symbol_rows = defaultdict(list)
    alias_symbols = defaultdict(set)
    for instrument in rows:
        symbol = str(instrument["symbol"] or "").strip().upper()
        name = str(instrument["company_name"] or "").strip()
        if symbol:
            symbol_rows[symbol].append(name)
        if symbol and name:
            normalized = _normalize_alias(name)
            if normalized:
                alias_symbols[normalized].add(symbol)

    collisions = [
        {"normalized_alias": alias, "symbols": sorted(symbols)}
        for alias, symbols in sorted(alias_symbols.items())
        if len(symbols) > 1
    ]
    return {
        "status": "COMPLETED", "read_only": True,
        "instrument_db_exists": True,
        "active_nse_cash_equity_rows": len(rows),
        "distinct_symbols": len(symbol_rows),
        "symbols_with_company_names": sum(any(names) for names in symbol_rows.values()),
        "rows_missing_company_names": sum(not bool(name) for names in symbol_rows.values() for name in names),
        "duplicate_symbol_rows": sum(max(0, len(names) - 1) for names in symbol_rows.values()),
        "normalized_alias_collision_count": len(collisions),
        "alias_collisions": collisions[:100],
        "alias_collisions_truncated": len(collisions) > 100,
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
