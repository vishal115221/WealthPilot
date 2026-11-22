"""Bounded, read-only context adapter for existing WealthPilot scanner output."""
from datetime import datetime, timezone
from math import isfinite

from config.capabilities import require_capability


_ALLOWED_FIELDS = (
    "symbol", "date", "close", "atr14", "prior_20_low", "sma20", "sma50",
    "rsi14", "macd_hist", "relative_volume", "score", "score_coverage",
    "trend_score", "momentum_score", "volume_score", "price_action_score",
    "signal", "risk_flags", "components", "data_source",
)
_MAX_CANDIDATES = 30
_ZERODHA_HISTORICAL_SOURCE = "Zerodha Kite historical candles"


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


def build_scanner_research_context(results, *, scanned_at=None, max_candidates=20, capability_db_path=None):
    """Convert scanner dictionaries into bounded context without trade authority.

    Scanner results are placed in market_context, not policy StrategySignals:
    their classification is descriptive and is not a LONG/NO_TRADE instruction.
    """
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capability("strategy.swing", **capability_kwargs)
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
        "data_sources": sources or [_ZERODHA_HISTORICAL_SOURCE],
        "candidate_count": len(candidates),
        "excluded_error_count": errors_excluded,
        "candidates": candidates,
        "data_freshness_note": (
            "Scanner values describe the latest available Zerodha historical candle "
            "at scan time; they are not guaranteed live prices."
        ),
        "research_only": True,
        "execution_authority": False,
        "risk_override_authority": False,
    }



_INTRADAY_ALLOWED_FIELDS = (
    "symbol", "overall", "rank_score", "score_direction", "timeframe_conflict",
    "daily_trend", "daily_close", "sma20", "sma50", "daily_as_of_ist",
    "15m_signal", "15m_bullish_checks", "15m_bearish_checks",
    "5m_signal", "5m_bullish_checks", "5m_bearish_checks",
    "last_intraday_close", "latest_high", "latest_low", "prior_20_high",
    "prior_20_low", "intraday_as_of_ist", "intraday_age_minutes",
    "data_status", "data_is_live", "relative_volume", "atr14",
    "data_source", "score_method",
)


def build_intraday_research_context(results, *, scanned_at=None, max_candidates=20, capability_db_path=None):
    """Convert automated intraday scanner rows into bounded research context."""
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capability("strategy.intraday", **capability_kwargs)
    if not isinstance(results, (list, tuple)):
        raise TypeError("Intraday scanner results must be a list or tuple.")
    if isinstance(max_candidates, bool) or not isinstance(max_candidates, int):
        raise TypeError("max_candidates must be an integer.")
    if not 1 <= max_candidates <= _MAX_CANDIDATES:
        raise ValueError(f"max_candidates must be between 1 and {_MAX_CANDIDATES}.")

    candidates = []
    errors_excluded = 0
    for result in results[:max_candidates]:
        if not isinstance(result, dict) or result.get("error") or result.get("overall") == "DATA_ERROR":
            errors_excluded += 1
            continue
        symbol = result.get("symbol")
        if not isinstance(symbol, str) or not symbol.strip():
            errors_excluded += 1
            continue
        candidate = {"symbol": symbol.strip().upper()}
        for field in _INTRADAY_ALLOWED_FIELDS:
            if field == "symbol" or field not in result:
                continue
            safe = _safe_value(result[field])
            if safe is not _OMIT:
                candidate[field] = safe
        # Fail closed if a source accidentally labels the data as live.
        candidate["data_is_live"] = False
        candidates.append(candidate)

    timestamp = scanned_at or datetime.now(timezone.utc).isoformat()
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise ValueError("scanned_at must be a non-empty ISO timestamp string.")

    return {
        "context_type": "INTRADAY_HISTORICAL_RESEARCH",
        "scanned_at": timestamp,
        "data_source": _ZERODHA_HISTORICAL_SOURCE,
        "candidate_count": len(candidates),
        "excluded_error_count": errors_excluded,
        "candidates": candidates,
        "data_freshness_note": (
            "Intraday candles are historical Zerodha data, not a live market feed. "
            "Use each candle timestamp and age/status; stale or conflicting timeframes "
            "must be treated as uncertainty, not as a trade trigger."
        ),
        "research_only": True,
        "execution_authority": False,
        "risk_override_authority": False,
    }
