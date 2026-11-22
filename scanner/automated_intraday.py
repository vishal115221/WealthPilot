"""Automated NSE intraday research scanner using daily and intraday context.

This scanner uses Zerodha Kite historical OHLCV candles for NSE equities.
It is research-only and never creates orders.
"""
from __future__ import annotations

import pandas as pd

from data.providers.zerodha_provider import ZerodhaMarketDataProvider
from config.capabilities import require_capability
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


def _directional_score(
    daily_direction: str,
    fifteen_signal: str,
    five_signal: str,
    relative_volume: float,
) -> tuple[int, str]:
    """Score evidence alignment on a transparent 0-10 research scale."""
    five_direction = five_signal.replace("_SETUP", "")
    fifteen_direction = fifteen_signal.replace("_SETUP", "")
    direction = daily_direction if daily_direction in {"BULLISH", "BEARISH"} else "NO_CLEAR"

    if direction == "NO_CLEAR":
        return 0, direction

    score = 2  # daily trend aligned with its SMA20/SMA50 structure
    if fifteen_direction == direction:
        score += 3
    elif fifteen_direction in {"BULLISH", "BEARISH"}:
        score -= 3  # explicit 15m conflict must materially reduce the score

    if five_direction == direction:
        score += 3
    elif five_direction in {"BULLISH", "BEARISH"}:
        score -= 2  # 5m counter-trend setup is a smaller, but real, penalty

    if relative_volume >= 1.5:
        score += 2
    elif relative_volume >= 1.0:
        score += 1
    return max(0, min(score, 10)), direction


def assess_intraday_data_age(timestamp, *, now=None) -> dict:
    """Describe candle age in IST; historical candles are not a streaming live feed."""
    candle_time = pd.Timestamp(timestamp)
    if candle_time.tzinfo is None:
        raise ValueError("Intraday candle timestamp must be timezone-aware.")
    candle_time = candle_time.tz_convert("Asia/Kolkata")
    current = pd.Timestamp.now(tz="Asia/Kolkata") if now is None else pd.Timestamp(now)
    if current.tzinfo is None:
        raise ValueError("Current time must be timezone-aware.")
    current = current.tz_convert("Asia/Kolkata")
    age_minutes = max(0.0, (current - candle_time).total_seconds() / 60.0)
    in_regular_session = (
        current.weekday() < 5
        and (current.hour, current.minute) >= (9, 15)
        and (current.hour, current.minute) < (15, 30)
    )
    if in_regular_session and age_minutes > 20:
        status = "STALE_DURING_MARKET_HOURS"
    elif in_regular_session:
        status = "RECENT_HISTORICAL_DATA"
    elif current.weekday() >= 5:
        status = "MARKET_CLOSED"
    else:
        status = "OUTSIDE_MARKET_HOURS"
    return {
        "intraday_age_minutes": round(age_minutes, 1),
        "data_status": status,
        "data_is_live": False,
    }


def scan_intraday_symbol(
    symbol: str,
    *,
    daily_fetcher=None,
    intraday_fetcher=None,
) -> dict:
    """Scan one NSE equity; injected fetchers make the logic testable."""
    require_capability("strategy.intraday")
    yahoo_symbol = normalize_nse_symbol(symbol)
    provider = None
    if daily_fetcher is None or intraday_fetcher is None:
        provider = ZerodhaMarketDataProvider()

    if daily_fetcher is None:
        daily_fetcher = lambda _symbol, period, interval: provider.get_historical_candles(
            _symbol, period=period, interval=interval, exchange="NSE"
        )
    if intraday_fetcher is None:
        intraday_fetcher = lambda _symbol, interval, lookback_days: provider.get_historical_candles(
            _symbol, period=f"{lookback_days}d", interval="5m", exchange="NSE"
        )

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
    intraday_timestamp = pd.Timestamp(five["timestamp"]).tz_convert("Asia/Kolkata")
    relative_volume = float(five["relative_volume"])
    rank_score, score_direction = _directional_score(
        daily_trend["direction"],
        fifteen["signal"],
        five["signal"],
        relative_volume,
    )
    data_age = assess_intraday_data_age(intraday_timestamp)
    return {
        "symbol": yahoo_symbol,
        "overall": combined["overall"],
        "rank_score": rank_score,
        "score_direction": score_direction,
        "timeframe_conflict": (
            (fifteen["signal"].replace("_SETUP", "") in {"BULLISH", "BEARISH"}
             and fifteen["signal"].replace("_SETUP", "") != score_direction)
            or (five["signal"].replace("_SETUP", "") in {"BULLISH", "BEARISH"}
                and five["signal"].replace("_SETUP", "") != score_direction)
        ),
        "daily_trend": daily_trend["direction"],
        "daily_close": round(daily_trend["close"], 2),
        "sma20": round(daily_trend["sma20"], 2),
        "sma50": round(daily_trend["sma50"], 2),
        "daily_as_of_ist": pd.Timestamp(daily_trend["as_of"]).tz_convert("Asia/Kolkata").isoformat(),
        "15m_signal": fifteen["signal"].replace("_SETUP", ""),
        "15m_bullish_checks": fifteen["bullish_points"],
        "15m_bearish_checks": fifteen["bearish_points"],
        "5m_signal": five["signal"].replace("_SETUP", ""),
        "5m_bullish_checks": five["bullish_points"],
        "5m_bearish_checks": five["bearish_points"],
        "last_intraday_close": round(five["close"], 2),
        "latest_high": round(five["latest_high"], 2) if five.get("latest_high") is not None else None,
        "latest_low": round(five["latest_low"], 2) if five.get("latest_low") is not None else None,
        "prior_20_high": round(five["prior_20_high"], 2) if five.get("prior_20_high") is not None else None,
        "prior_20_low": round(five["prior_20_low"], 2) if five.get("prior_20_low") is not None else None,
        "intraday_as_of_ist": intraday_timestamp.isoformat(),
        **data_age,
        "relative_volume": round(relative_volume, 2),
        "atr14": round(five["atr14"], 2) if five["atr14"] is not None else None,
        "data_source": "Zerodha Kite historical candles",
        "research_only": True,
        "score_method": "Daily alignment 2 + 15m alignment 3 + 5m alignment 3 + relative volume 0-2; max 10",
    }


def scan_intraday_universe(
    symbols: list[str],
    *,
    daily_fetcher=None,
    intraday_fetcher=None,
) -> list[dict]:
    """Scan up to 25 distinct NSE symbols and retain per-symbol data errors."""
    require_capability("strategy.intraday")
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
                "data_source": "Zerodha Kite historical candles",
                "research_only": True,
            })

    return sorted(
        results,
        key=lambda item: (item["rank_score"], item.get("intraday_age_minutes", float("inf")) * -1, item["symbol"]),
        reverse=True,
    )
