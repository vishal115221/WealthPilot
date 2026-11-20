"""Bounded, read-only context adapter for existing WealthPilot scanner output."""
from datetime import datetime, timezone
from math import isfinite


_ALLOWED_FIELDS = (
    "symbol", "date", "close", "atr14", "prior_20_low", "sma20", "sma50",
    "rsi14", "macd_hist", "relative_volume", "score", "score_coverage",
    "trend_score", "momentum_score", "volume_score", "price_action_score",
    "signal", "risk_flags", "components", "data_source",
)
_MAX_CANDIDATES = 30


def _safe_value(value):
    """Return JSON-safe primitive/container values; omit unsupported objects."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if isfinite(value) else None
    if isinstance(value, dict):
        return {
            str(key)[:80]: safe
            for key, item in value.items()
            if (safe := _safe_value(item)) is not _OMIT
        }
    if isinstance(value, (list, tuple)):
        return [safe for item in value if (safe := _safe_value(item)) is not _OMIT]
    return _OMIT


_OMIT = object()


def build_scanner_research_context(results, *, scanned_at=None, max_candidates=20):
    """Convert scanner dictionaries into bounded context without trade authority.

    Scanner results are placed in market_context, not policy StrategySignals:
    their classification is descriptive and is not a LONG/NO_TRADE instruction.
    """
    if not isinstance(results, (list, tuple)):
        raise TypeError("Scanner results must be a list or tuple.")
    if isinstance(max_candidates, bool) or not isinstance(max_candidates, int):
        raise TypeError("max_candidates must be an integer.")
    if not 1 <= max_candidates <= _MAX_CANDIDATES:
        raise ValueError(f"max_candidates must be between 1 and {_MAX_CANDIDATES}.")

    candidates = []
    errors_excluded = 0
    for result in results[:max_candidates]:
        if not isinstance(result, dict):
            errors_excluded += 1
            continue
        if result.get("error") or result.get("signal") == "DATA_ERROR":
            errors_excluded += 1
            continue
        symbol = result.get("symbol")
        if not isinstance(symbol, str) or not symbol.strip():
            errors_excluded += 1
            continue
        candidate = {"symbol": symbol.strip().upper()}
        for field in _ALLOWED_FIELDS:
            if field == "symbol" or field not in result:
                continue
            safe = _safe_value(result[field])
            if safe is not _OMIT:
                candidate[field] = safe
        candidates.append(candidate)

    timestamp = scanned_at or datetime.now(timezone.utc).isoformat()
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise ValueError("scanned_at must be a non-empty ISO timestamp string.")

    sources = sorted({
        item["data_source"] for item in candidates
        if isinstance(item.get("data_source"), str)
    })
    return {
        "context_type": "HISTORICAL_SCANNER_RESEARCH",
        "scanned_at": timestamp,
        "data_sources": sources or ["Yahoo Finance historical (third-party)"],
        "candidate_count": len(candidates),
        "excluded_error_count": errors_excluded,
        "candidates": candidates,
        "data_freshness_note": (
            "Scanner values describe the latest available historical candle at scan time; "
            "they are not guaranteed live prices."
        ),
        "research_only": True,
        "execution_authority": False,
        "risk_override_authority": False,
    }
