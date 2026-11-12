"""Watchlist scanner producing descriptive research signals, not orders."""
from data.market_data import fetch_history
from scanner.indicators import add_indicators


def scan_symbol(symbol: str, period: str = "6mo") -> dict:
    frame = add_indicators(fetch_history(symbol, period=period))
    latest = frame.dropna(subset=["SMA_20", "SMA_50", "RSI_14"]).iloc[-1]
    close = float(latest["Close"])
    sma20 = float(latest["SMA_20"])
    sma50 = float(latest["SMA_50"])
    rsi = float(latest["RSI_14"])

    if close > sma20 > sma50 and 45 <= rsi <= 70:
        signal = "BULLISH_SETUP"
    elif close < sma20 < sma50 and rsi < 55:
        signal = "BEARISH_SETUP"
    else:
        signal = "NO_CLEAR_SETUP"

    return {
        "symbol": symbol,
        "date": str(frame.index[-1].date()),
        "close": close,
        "sma20": sma20,
        "sma50": sma50,
        "rsi14": rsi,
        "signal": signal,
    }


def scan_watchlist(symbols: list[str]) -> list[dict]:
    results = []
    for symbol in symbols:
        try:
            results.append(scan_symbol(symbol))
        except Exception as exc:
            results.append({"symbol": symbol, "signal": "DATA_ERROR", "error": str(exc)})
    return results
