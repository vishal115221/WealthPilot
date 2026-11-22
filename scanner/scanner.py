"""Explainable multi-factor watchlist scanner; research signals only."""
import pandas as pd

from data.market_data import fetch_history
from scanner.indicators import add_indicators
from config.capabilities import require_capability


def score_latest_candle(frame: pd.DataFrame, symbol: str) -> dict:
    """Score the latest candle using available OHLCV evidence.

    Weights: trend 30, momentum 25, volume 20, price action 25.
    If volume is unavailable, the score is normalized over the available
    components and coverage is reported so the score is not misrepresented.
    """
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("Historical price data is empty.")
    required = {"Open", "High", "Low", "Close"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(f"Missing required OHLC columns: {sorted(missing)}")

    data = add_indicators(frame)
    valid = data.dropna(subset=["SMA_20", "SMA_50", "RSI_14"])
    if valid.empty:
        raise ValueError("At least 50 valid daily candles are required.")

    latest = valid.iloc[-1]
    close = float(latest["Close"])
    sma20 = float(latest["SMA_20"])
    sma50 = float(latest["SMA_50"])
    ema20 = float(latest["EMA_20"])
    rsi = float(latest["RSI_14"])
    macd_hist = float(latest["MACD_HIST"])

    trend = 0
    trend += 10 if close > sma20 else 0
    trend += 10 if sma20 > sma50 else 0
    trend += 10 if close > ema20 else 0

    momentum = 0
    if 50 <= rsi <= 65:
        momentum += 15
    elif 45 <= rsi < 50 or 65 < rsi <= 70:
        momentum += 10
    elif 40 <= rsi < 45 or 70 < rsi <= 80:
        momentum += 5
    if macd_hist > 0:
        momentum += 10

    volume_score = None
    relative_volume = None
    if "RELATIVE_VOLUME" in data.columns:
        raw_volume = latest.get("RELATIVE_VOLUME")
        if pd.notna(raw_volume):
            relative_volume = float(raw_volume)
            up_candle = close > float(latest["Open"])
            if relative_volume >= 1.5:
                volume_score = 20 if up_candle else 5
            elif relative_volume >= 1.1:
                volume_score = 15 if up_candle else 5
            else:
                volume_score = 10 if up_candle else 5

    price_action = 12
    breakout = False
    breakdown = False
    prior_high = latest.get("PRIOR_20_HIGH")
    prior_low = latest.get("PRIOR_20_LOW")
    if pd.notna(prior_high) and close > float(prior_high):
        price_action = 25
        breakout = True
    elif pd.notna(prior_low) and close < float(prior_low):
        price_action = 0
        breakdown = True
    elif close > sma20:
        price_action = 18
    elif close < sma20:
        price_action = 7

    components = {
        "trend": {"score": trend, "max": 30},
        "momentum": {"score": momentum, "max": 25},
        "price_action": {"score": price_action, "max": 25},
    }
    available_weight = 80
    weighted_score = trend + momentum + price_action
    if volume_score is not None:
        components["volume"] = {"score": volume_score, "max": 20}
        available_weight = 100
        weighted_score += volume_score

    score = round(weighted_score / available_weight * 100)
    if score >= 70:
        classification = "BULLISH_SETUP"
    elif score <= 35:
        classification = "BEARISH_SETUP"
    else:
        classification = "NEUTRAL"

    risk_flags = []
    if rsi > 70:
        risk_flags.append("RSI_OVERBOUGHT")
    elif rsi < 30:
        risk_flags.append("RSI_OVERSOLD")
    if volume_score is None:
        risk_flags.append("VOLUME_DATA_UNAVAILABLE")
    if breakout:
        risk_flags.append("20_DAY_BREAKOUT")
    if breakdown:
        risk_flags.append("20_DAY_BREAKDOWN")

    return {
        "symbol": symbol,
        "date": str(data.index[-1].date()),
        "close": round(close, 2),
        "atr14": (
            round(float(latest["ATR_14"]), 4)
            if "ATR_14" in latest.index and pd.notna(latest["ATR_14"])
            else None
        ),
        "prior_20_low": (
            round(float(latest["PRIOR_20_LOW"]), 2)
            if "PRIOR_20_LOW" in latest.index and pd.notna(latest["PRIOR_20_LOW"])
            else None
        ),
        "sma20": round(sma20, 2),
        "sma50": round(sma50, 2),
        "rsi14": round(rsi, 2),
        "macd_hist": round(macd_hist, 4),
        "relative_volume": (
            round(relative_volume, 2) if relative_volume is not None else None
        ),
        "score": score,
        "score_coverage": f"{available_weight}%",
        "trend_score": trend,
        "momentum_score": momentum,
        "volume_score": volume_score,
        "price_action_score": price_action,
        "signal": classification,
        "risk_flags": ", ".join(risk_flags) if risk_flags else "NONE",
        "components": components,
    }


def scan_symbol(symbol: str, period: str = "6mo") -> dict:
    """Fetch Zerodha historical candles and score the latest available candle."""
    require_capability("strategy.swing")
    result = score_latest_candle(
        fetch_history(symbol, period=period),
        symbol.strip().upper(),
    )
    result["data_source"] = "Zerodha Kite historical candles"
    return result


def scan_watchlist(symbols: list[str]) -> list[dict]:
    """Scan a watchlist only when the Swing strategy capability is active."""
    require_capability("strategy.swing")
    results = []
    for symbol in symbols:
        try:
            results.append(scan_symbol(symbol))
        except Exception as exc:
            results.append({
                "symbol": symbol,
                "signal": "DATA_ERROR",
                "error": str(exc),
            })
    return results
