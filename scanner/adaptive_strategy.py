"""Deterministic market-regime classification and adaptive strategy ranking.

This module does not predict guaranteed profitability. It classifies completed
market candles, adjusts strategy suitability by regime, and only incorporates
historical strategy-performance evidence when the sample is sufficiently large.
"""
from __future__ import annotations

from math import isfinite

import pandas as pd


MIN_PERFORMANCE_TRADES = 30
MAX_PERFORMANCE_MULTIPLIER = 1.20
MIN_PERFORMANCE_MULTIPLIER = 0.80

# Suitability is a modest prior, not a hard strategy filter. Every enabled
# strategy remains evaluated; regime changes ranking, never evaluation coverage.
_REGIME_PRIORS = {
    "TRENDING_BULLISH": {
        "swing.trend_following": 1.12,
        "swing.ma_crossover": 1.10,
        "swing.breakout": 1.08,
        "swing.pullback": 1.12,
        "swing.rsi_momentum": 1.08,
        "swing.macd_momentum": 1.08,
        "swing.mean_reversion": 0.88,
        "swing.relative_strength": 1.12,
        "intraday.vwap_breakout": 1.08,
        "intraday.opening_range_breakout": 1.08,
        "intraday.volume_breakout": 1.08,
        "intraday.prior_day_levels": 1.05,
    },
    "TRENDING_BEARISH": {
        "swing.trend_following": 1.10,
        "swing.ma_crossover": 1.08,
        "swing.breakout": 1.06,
        "swing.pullback": 1.08,
        "swing.rsi_momentum": 1.05,
        "swing.macd_momentum": 1.08,
        "swing.mean_reversion": 0.88,
        "swing.relative_strength": 1.05,
        "intraday.vwap_breakout": 1.06,
        "intraday.opening_range_breakout": 1.06,
        "intraday.volume_breakout": 1.06,
        "intraday.prior_day_levels": 1.05,
    },
    "SIDEWAYS": {
        "swing.trend_following": 0.88,
        "swing.ma_crossover": 0.90,
        "swing.breakout": 0.92,
        "swing.pullback": 0.96,
        "swing.rsi_momentum": 0.96,
        "swing.macd_momentum": 0.90,
        "swing.mean_reversion": 1.12,
        "swing.relative_strength": 0.96,
        "intraday.vwap_breakout": 0.96,
        "intraday.opening_range_breakout": 0.90,
        "intraday.volume_breakout": 0.92,
        "intraday.prior_day_levels": 0.96,
    },
    "HIGH_VOLATILITY": {
        "swing.trend_following": 0.94,
        "swing.ma_crossover": 0.92,
        "swing.breakout": 1.02,
        "swing.pullback": 0.88,
        "swing.rsi_momentum": 0.92,
        "swing.macd_momentum": 0.94,
        "swing.mean_reversion": 0.82,
        "swing.relative_strength": 0.96,
        "intraday.vwap_breakout": 1.02,
        "intraday.opening_range_breakout": 1.04,
        "intraday.volume_breakout": 1.08,
        "intraday.prior_day_levels": 1.02,
    },
    "LOW_VOLATILITY": {
        "swing.trend_following": 0.94,
        "swing.ma_crossover": 0.94,
        "swing.breakout": 1.04,
        "swing.pullback": 1.02,
        "swing.rsi_momentum": 0.96,
        "swing.macd_momentum": 0.94,
        "swing.mean_reversion": 1.02,
        "swing.relative_strength": 1.02,
        "intraday.vwap_breakout": 0.96,
        "intraday.opening_range_breakout": 1.04,
        "intraday.volume_breakout": 1.02,
        "intraday.prior_day_levels": 0.96,
    },
    "UNCLASSIFIED": {},
}


def classify_market_regime(frame: pd.DataFrame) -> dict:
    """Classify a broad-market daily OHLCV frame using completed candles only."""
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("A non-empty broad-market candle frame is required.")
    required = {"High", "Low", "Close"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError("Market candles are missing: " + ", ".join(sorted(missing)))
    if len(frame) < 55:
        return {
            "regime": "UNCLASSIFIED",
            "confidence": 0.0,
            "reason": "At least 55 daily candles are required.",
            "as_of": str(frame.index[-1]),
            "research_only": True,
        }

    close = pd.to_numeric(frame["Close"], errors="coerce")
    high = pd.to_numeric(frame["High"], errors="coerce")
    low = pd.to_numeric(frame["Low"], errors="coerce")
    if close.isna().any() or high.isna().any() or low.isna().any():
        raise ValueError("Market candles contain missing or non-numeric prices.")
    if (close <= 0).any() or (high <= 0).any() or (low <= 0).any():
        raise ValueError("Market candle prices must be positive.")

    sma20 = close.rolling(20).mean()
    sma50 = close.rolling(50).mean()
    returns = close.pct_change()
    recent_vol = float(returns.tail(20).std(ddof=0))
    baseline_vol = float(returns.tail(50).std(ddof=0))
    last = float(close.iloc[-1])
    ma20, ma50 = float(sma20.iloc[-1]), float(sma50.iloc[-1])
    slope20 = float((sma20.iloc[-1] / sma20.iloc[-6]) - 1) if sma20.iloc[-6] else 0.0

    if not all(isfinite(value) for value in (recent_vol, baseline_vol, last, ma20, ma50, slope20)):
        regime = "UNCLASSIFIED"
        reason = "Insufficient valid values for regime classification."
        confidence = 0.0
    elif baseline_vol > 0 and recent_vol >= baseline_vol * 1.5:
        regime = "HIGH_VOLATILITY"
        reason = "Recent 20-session realized volatility is at least 1.5x its 50-session baseline."
        confidence = min(1.0, recent_vol / (baseline_vol * 2.0))
    elif last > ma20 > ma50 and slope20 > 0.002:
        # Directional structure takes precedence over a quiet but persistent trend.
        regime = "TRENDING_BULLISH"
        reason = "Close is above rising SMA20 and SMA50."
        confidence = min(1.0, 0.5 + abs(slope20) * 20)
    elif last < ma20 < ma50 and slope20 < -0.002:
        regime = "TRENDING_BEARISH"
        reason = "Close is below falling SMA20 and SMA50."
        confidence = min(1.0, 0.5 + abs(slope20) * 20)
    elif baseline_vol > 0 and recent_vol <= baseline_vol * 0.65:
        regime = "LOW_VOLATILITY"
        reason = "Recent 20-session realized volatility is at most 0.65x its 50-session baseline."
        confidence = min(1.0, baseline_vol / max(recent_vol, 1e-12) / 2.0)
    else:
        regime = "SIDEWAYS"
        reason = "Trend alignment is mixed and volatility is not at an extreme."
        confidence = 0.55

    return {
        "regime": regime,
        "confidence": round(float(confidence), 4),
        "reason": reason,
        "as_of": frame.index[-1].isoformat() if hasattr(frame.index[-1], "isoformat") else str(frame.index[-1]),
        "realized_volatility_20d": round(recent_vol, 6),
        "realized_volatility_50d": round(baseline_vol, 6),
        "close": round(last, 4),
        "sma20": round(ma20, 4),
        "sma50": round(ma50, 4),
        "sma20_slope_5d": round(slope20, 6),
        "research_only": True,
    }


def _performance_multiplier(performance: dict | None, strategy_id: str) -> float:
    """Use bounded historical evidence only after a minimum sample threshold."""
    item = (performance or {}).get(strategy_id)
    if not isinstance(item, dict):
        return 1.0
    trades = item.get("out_of_sample_trades", 0)
    try:
        trades = int(trades)
        profit_factor = float(item.get("out_of_sample_profit_factor"))
        expectancy = float(item.get("out_of_sample_expectancy_r"))
    except (TypeError, ValueError):
        return 1.0
    if trades < MIN_PERFORMANCE_TRADES or not isfinite(profit_factor) or not isfinite(expectancy):
        return 1.0
    # Small adjustment only: avoid letting a short hot streak dominate a live setup.
    raw = 1.0 + max(-0.2, min(0.2, (profit_factor - 1.0) * 0.15 + expectancy * 0.05))
    return max(MIN_PERFORMANCE_MULTIPLIER, min(MAX_PERFORMANCE_MULTIPLIER, raw))


def rank_adaptive_candidates(
    candidates: list[dict],
    market_regime: dict,
    *,
    strategy_performance: dict | None = None,
) -> list[dict]:
    """Rank deterministic LONG candidates with regime priors and validated evidence.

    Candidate base scores are never changed. The adjusted score is a separate
    field, and every candidate retains its original strategy and evidence.
    """
    if not isinstance(candidates, list):
        raise TypeError("candidates must be a list.")
    regime = (market_regime or {}).get("regime", "UNCLASSIFIED")
    priors = _REGIME_PRIORS.get(regime, {})
    ranked = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        signal = candidate.get("signal")
        if signal is None or getattr(signal, "direction", None) != "LONG":
            continue
        strategy_id = str(candidate.get("strategy_id") or "")
        base_score = getattr(signal, "score", None)
        if isinstance(base_score, bool) or not isinstance(base_score, (int, float)):
            continue
        suitability = float(priors.get(strategy_id, 1.0))
        evidence = _performance_multiplier(strategy_performance, strategy_id)
        adjusted = round(float(base_score) * suitability * evidence, 2)
        ranked.append({
            **candidate,
            "base_score": float(base_score),
            "regime_suitability": round(suitability, 4),
            "historical_performance_multiplier": round(evidence, 4),
            "adaptive_score": adjusted,
            "market_regime": regime,
        })
    ranked.sort(
        key=lambda item: (
            item["adaptive_score"],
            item["base_score"],
            item["signal"].symbol,
            item["strategy_id"],
        ),
        reverse=True,
    )
    return ranked
