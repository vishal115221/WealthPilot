"""Automated NSE intraday research scanner using daily and intraday context.

This first release scans a bounded, user-selected universe with Yahoo Finance
historical data. It is research-only and never creates orders.
"""
from __future__ import annotations

import pandas as pd

from data.market_data import fetch_history
from data.yahoo_intraday import fetch_yahoo_intraday_candles
from scanner.multi_timeframe import (
    build_multi_timeframe_summary,
    classify_daily_trend,
    combine_three_timeframes,
)


MAX_SCAN_SYMBOLS = 25


def normalize_nse_symbol(symbol: str) -> str:
    value = str(symbol).strip().upper()
    if not value:
        raise ValueError("Symbol cannot be blank.")
    return value if value.endswith(".NS") else f"{value}.NS"


def _alignment_rank(overall: str) -> int:
    return {
        "BULLISH_ALIGNMENT": 4,
        "BEARISH_ALIGNMENT": 4,
        "5M_COUNTER_TREND": 3,
        "5M_SETUP_UNCONFIRMED": 2,
        "15M_NOT_CONFIRMED": 1,
        "DAILY_TREND_UNCONFIRMED": 1,
        "DAILY_15M_CONFLICT": 1,
    }.get(overall, 0)


def scan_intraday_symbol(
    symbol: str,
    *,
    daily_fetcher=None,
    intraday_fetcher=None,
) -> dict:
    """Scan one NSE equity; injected fetchers make the logic testable."""
    daily_fetcher = daily_fetcher or fetch_history
    intraday_fetcher = intraday_fetcher or fetch_yahoo_intraday_candles
    yahoo_symbol = normalize_nse_symbol(symbol)

    daily = daily_fetcher(yahoo_symbol, period="6mo", interval="1d")
    intraday = intraday_fetcher(
        yahoo_symbol, interval="5 minutes", lookback_days=5
    )
    daily_trend = classify_daily_trend(daily)
    intraday_summary = build_multi_timeframe_summary(intraday)
    combined = combine_three_timeframes(
        daily_trend,
        intraday_summary["timeframes"]["15-minute"],
        intraday_summary["timeframes"]["5-minute"],
    )

    five = combined["timeframes"]["5-minute"]
    fifteen = combined["timeframes"]["15-minute"]
    return {
        "symbol": yahoo_symbol,
        "overall": combined["overall"],
        "rank_score": _alignment_rank(combined["overall"]),
        "daily_trend": daily_trend["direction"],
        "daily_close": round(daily_trend["close"], 2),
        "sma20": round(daily_trend["sma20"], 2),
        "sma50": round(daily_trend["sma50"], 2),
        "daily_as_of": str(daily_trend["as_of"]),
        "15m_signal": fifteen["signal"].replace("_SETUP", ""),
        "15m_bullish_checks": fifteen["bullish_points"],
        "15m_bearish_checks": fifteen["bearish_points"],
        "5m_signal": five["signal"].replace("_SETUP", ""),
        "5m_bullish_checks": five["bullish_points"],
        "5m_bearish_checks": five["bearish_points"],
        "last_intraday_close": round(five["close"], 2),
        "intraday_as_of": pd.Timestamp(five["timestamp"]).tz_convert("Asia/Kolkata").isoformat(),
        "relative_volume": round(five["relative_volume"], 2),
        "atr14": round(five["atr14"], 2) if five["atr14"] is not None else None,
        "data_source": "Yahoo Finance historical (third-party)",
        "research_only": True,
    }


def scan_intraday_universe(
    symbols: list[str],
    *,
    daily_fetcher=None,
    intraday_fetcher=None,
) -> list[dict]:
    """Scan up to 25 distinct NSE symbols and retain per-symbol data errors."""
    cleaned = list(dict.fromkeys(
        normalize_nse_symbol(symbol) for symbol in symbols if str(symbol).strip()
    ))
    if not cleaned:
        raise ValueError("Provide at least one NSE symbol.")
    if len(cleaned) > MAX_SCAN_SYMBOLS:
        raise ValueError(f"Scan is limited to {MAX_SCAN_SYMBOLS} symbols per run.")

    results = []
    for symbol in cleaned:
        try:
            results.append(scan_intraday_symbol(
                symbol,
                daily_fetcher=daily_fetcher,
                intraday_fetcher=intraday_fetcher,
            ))
        except Exception as exc:
            results.append({
                "symbol": symbol,
                "overall": "DATA_ERROR",
                "rank_score": -1,
                "error": str(exc),
                "data_source": "Yahoo Finance historical (third-party)",
                "research_only": True,
            })

    return sorted(
        results,
        key=lambda item: (item["rank_score"], item["symbol"]),
        reverse=True,
    )
