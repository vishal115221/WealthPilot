"""Research-only NSE F&O scanner using Zerodha instrument metadata and candles.

Signals are deterministic technical setups, not probabilities or trade instructions.
No broker order API is called from this module.
"""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo
from math import isfinite

import pandas as pd

from config.capabilities import require_capabilities
from instruments.models import AssetClass, InstrumentType, Market, OptionType
from instruments.store import InstrumentStore

HORIZONS = {"INTRADAY": {"period": "5d", "interval": "5m"},
            "SWING": {"period": "6mo", "interval": "1d"}}
MAX_OPTION_SPREAD_PCT = 3.0
IST = ZoneInfo("Asia/Kolkata")


def _quote_timestamp_as_ist(value):
    """Normalize Kite exchange-local quote timestamps to an aware IST ISO string.

    Kite quote timestamps are exchange-local. A naive datetime/string is therefore
    interpreted as IST, never as the workstation timezone. Missing or malformed
    timestamps remain unavailable so proposal creation fails closed.
    """
    if value is None:
        return None
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).strip().replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=IST)
    else:
        stamp = stamp.astimezone(IST)
    return stamp.isoformat()


def _number(value, default=None):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if isfinite(result) else default


def _indicators(frame):
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("No OHLCV candles available.")
    required = {"Open", "High", "Low", "Close", "Volume"}
    if not required.issubset(frame.columns):
        raise ValueError(f"Candles missing required columns: {sorted(required - set(frame.columns))}")
    data = frame.copy().sort_index()
    for column in required:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data = data.dropna(subset=["High", "Low", "Close"])
    if len(data) < 55:
        raise ValueError("At least 55 valid candles are required for the EMA trend filter.")
    close = data["Close"]
    previous = close.shift(1)
    tr = pd.concat([data["High"] - data["Low"],
                    (data["High"] - previous).abs(),
                    (data["Low"] - previous).abs()], axis=1).max(axis=1)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, 1e-12)
    rsi = 100 - 100 / (1 + rs)
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    atr = tr.ewm(alpha=1 / 14, adjust=False).mean()
    prior_high = data["High"].shift(1).rolling(20).max()
    prior_low = data["Low"].shift(1).rolling(20).min()
    out = {"close": _number(close.iloc[-1]), "ema20": _number(ema20.iloc[-1]),
           "ema50": _number(ema50.iloc[-1]), "rsi14": _number(rsi.iloc[-1]),
           "atr14": _number(atr.iloc[-1]), "prior_high20": _number(prior_high.iloc[-1]),
           "prior_low20": _number(prior_low.iloc[-1]), "timestamp": str(data.index[-1])}
    if any(out[k] is None for k in ("close", "ema20", "ema50", "rsi14", "atr14")):
        raise ValueError("Latest candle indicators are incomplete.")
    return out


def classify_underlying(frame):
    """Return a transparent directional setup with ATR-based underlying levels."""
    v = _indicators(frame)
    close, e20, e50, rsi, atr = v["close"], v["ema20"], v["ema50"], v["rsi14"], v["atr14"]
    breakout_up = v["prior_high20"] is not None and close > v["prior_high20"]
    breakout_down = v["prior_low20"] is not None and close < v["prior_low20"]
    bullish = close > e20 > e50 and 52 <= rsi <= 75
    bearish = close < e20 < e50 and 25 <= rsi <= 48
    if bullish and (breakout_up or rsi >= 58):
        direction, option_type = "BULLISH", OptionType.CALL
        reason = "EMA20 above EMA50; RSI confirms bullish momentum"
    elif bearish and (breakout_down or rsi <= 42):
        direction, option_type = "BEARISH", OptionType.PUT
        reason = "EMA20 below EMA50; RSI confirms bearish momentum"
    else:
        return {**v, "direction": "NEUTRAL", "option_type": None,
                "reason": "Trend, momentum and breakout filters are not aligned.",
                "score": 0, "underlying_stop": None, "underlying_target": None}
    stop = close - 1.5 * atr if direction == "BULLISH" else close + 1.5 * atr
    target = close + 3 * atr if direction == "BULLISH" else close - 3 * atr
    score = min(75, 60 + (10 if breakout_up or breakout_down else 0)
                + (5 if abs(rsi - 50) >= 15 else 0))
    return {**v, "direction": direction, "option_type": option_type, "reason": reason,
            "score": score, "underlying_stop": round(stop, 2),
            "underlying_target": round(target, 2)}


def _quote_metrics(quote):
    last = _number(quote.get("last_price"))
    volume, oi = _number(quote.get("volume"), 0), _number(quote.get("oi"), 0)
    depth = quote.get("depth") or {}
    bid = _number(((depth.get("buy") or [{}])[0]).get("price"))
    ask = _number(((depth.get("sell") or [{}])[0]).get("price"))
    spread = ((ask - bid) / last * 100) if last and bid is not None and ask is not None and ask >= bid else None
    return last, volume, oi, bid, ask, spread


def _select_contract(contracts, underlying, option_type, today, spot):
    eligible = [x for x in contracts if x.active and x.underlying_symbol == underlying
                and x.expiry and x.expiry >= today and x.option_type == option_type
                and x.instrument_type == InstrumentType.OPTION]
    if not eligible:
        return None
    expiry = min(x.expiry for x in eligible)
    same_expiry = [x for x in eligible if x.expiry == expiry]
    return min(same_expiry, key=lambda x: (abs(float(x.strike) - spot), float(x.strike)))


def scan_fno_universe(store: InstrumentStore, *, horizon="INTRADAY",
                      candle_fetcher, quote_fetcher, today=None, progress_callback=None,
                      capability_db_path=None):
    """Scan every active NSE stock-F&O underlying; dependencies are injectable."""
    horizon = str(horizon).upper()
    if horizon not in HORIZONS:
        raise ValueError("horizon must be INTRADAY or SWING.")
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capabilities(("market.india", "exchange.nse", "segment.nse_cash",
                          "segment.nfo_options", "strategy.options"), **capability_kwargs)
    today = today or date.today()
    contracts = store.list_instruments(market=Market.INDIA, exchange="NFO", active_only=True)
    stock_contracts = [x for x in contracts if x.asset_class == AssetClass.EQUITY
                       and x.instrument_type in (InstrumentType.FUTURE, InstrumentType.OPTION)]
    underlyings = sorted({x.underlying_symbol for x in stock_contracts if x.underlying_symbol})
    if not underlyings:
        raise ValueError("No active stock F&O contracts. Refresh the Zerodha NFO instrument master first.")
    cfg = HORIZONS[horizon]
    results, errors, option_jobs, future_jobs = [], [], [], []
    for i, underlying in enumerate(underlyings, 1):
        try:
            frame = candle_fetcher(underlying, "NSE", "segment.nse_cash", cfg["period"], cfg["interval"])
            signal = classify_underlying(frame)
            row = {"underlying": underlying, "horizon": horizon, "direction": signal["direction"],
                   "score": signal["score"], "spot": signal["close"], "rsi14": round(signal["rsi14"], 2),
                   "ema20": round(signal["ema20"], 2), "ema50": round(signal["ema50"], 2),
                   "underlying_stop": signal["underlying_stop"], "underlying_target": signal["underlying_target"],
                   "reason": signal["reason"], "candle_timestamp": signal["timestamp"],
                   "underlying_atr14": signal["atr14"], "status": "NO_SETUP"}
            if signal["direction"] != "NEUTRAL":
                option = _select_contract(stock_contracts, underlying, signal["option_type"],
                                          today, signal["close"])
                futures = [x for x in stock_contracts if x.underlying_symbol == underlying
                           and x.instrument_type == InstrumentType.FUTURE and x.expiry and x.expiry >= today]
                row["future_contract"] = min(futures, key=lambda x: x.expiry) if futures else None
                # Futures remain research-only; no futures quote collection or entry.
                row["status"] = "DIRECTIONAL_SETUP" if option else "NO_OPTION_CONTRACT"
                if option:
                    option_jobs.append((row, option))
            results.append(row)
        except Exception as exc:
            errors.append({"underlying": underlying, "error": str(exc)})
        if progress_callback:
            progress_callback({"completed": i, "total": len(underlyings), "underlying": underlying})

    premium_history_completed = 0
    for offset in range(0, len(option_jobs), 100):
        batch = option_jobs[offset:offset + 100]
        symbols = [f"NFO:{x.provider_symbol or x.symbol}" for _, x in batch]
        try:
            quotes = quote_fetcher(symbols, "segment.nfo_options")
        except Exception as exc:
            for row, _ in batch:
                row["status"], row["contract_error"] = "QUOTE_UNAVAILABLE", str(exc)
            if progress_callback:
                progress_callback({
                    "stage": "OPTION_QUOTES",
                    "completed": min(offset + len(batch), len(option_jobs)),
                    "total": len(option_jobs),
                    "batch": offset // 100 + 1,
                    "batch_total": (len(option_jobs) + 99) // 100,
                    "error": str(exc)[:200],
                })
            continue
        if progress_callback:
            progress_callback({
                "stage": "OPTION_QUOTES",
                "completed": min(offset + len(batch), len(option_jobs)),
                "total": len(option_jobs),
                "batch": offset // 100 + 1,
                "batch_total": (len(option_jobs) + 99) // 100,
            })
        for row, instrument in batch:
            symbol = f"NFO:{instrument.provider_symbol or instrument.symbol}"
            last, volume, oi, bid, ask, spread = _quote_metrics(quotes.get(symbol) or {})
            if last is None or volume <= 0 or oi <= 0:
                row["status"] = "ILLIQUID_OR_MISSING_QUOTE"
                continue
            if spread is None or spread > MAX_OPTION_SPREAD_PCT:
                row["status"] = "SPREAD_TOO_WIDE_OR_MISSING_DEPTH"
                continue
            try:
                premium_frame = candle_fetcher(instrument.provider_symbol or instrument.symbol,
                                               "NFO", "segment.nfo_options",
                                               cfg["period"], cfg["interval"])
                premium = _indicators(premium_frame)
                entry, atr = last, premium["atr14"]
                stop, target = entry - 1.5 * atr, entry + 3 * atr
                if stop <= 0 or target <= entry:
                    raise ValueError("Premium ATR produced invalid stop/target.")
                row.update({"status": "RESEARCH_CANDIDATE",
                            "recommendation": "BUY CALL" if instrument.option_type == OptionType.CALL else "BUY PUT",
                            "contract_symbol": instrument.provider_symbol or instrument.symbol,
                            "option_contract": instrument,
                            "quote_timestamp": _quote_timestamp_as_ist((quotes.get(symbol) or {}).get("timestamp")),
                            "option_type": instrument.option_type.value, "expiry": instrument.expiry.isoformat(),
                            "strike": float(instrument.strike), "lot_size": instrument.lot_size,
                            "entry_premium": round(entry, 2), "bid": bid, "ask": ask,
                            "spread_pct": round(spread, 3), "volume": int(volume), "open_interest": int(oi),
                            "premium_atr14": round(atr, 3), "premium_stop_loss": round(stop, 2),
                            "premium_target": round(target, 2), "risk_reward": 2.0,
                            "premium_candle_timestamp": premium["timestamp"],
                            "confidence_score": row["score"],
                            "confidence_type": "rule-based confluence score; not probability"})
            except Exception as exc:
                row["status"], row["contract_error"] = "PREMIUM_HISTORY_UNAVAILABLE", str(exc)
            premium_history_completed += 1
            if progress_callback:
                progress_callback({
                    "stage": "OPTION_HISTORY",
                    "completed": premium_history_completed,
                    "total": len(option_jobs),
                    "contract": instrument.provider_symbol or instrument.symbol,
                })

    results.sort(key=lambda x: (x["status"] == "RESEARCH_CANDIDATE", x.get("score", 0)), reverse=True)
    return {"horizon": horizon, "universe_count": len(underlyings),
            "setup_count": sum(x["direction"] != "NEUTRAL" for x in results),
            "candidate_count": sum(x["status"] == "RESEARCH_CANDIDATE" for x in results),
            "results": results, "errors": errors,
            "data_source": "Zerodha Kite; NSE underlying + NFO contract data", "research_only": True}


def scan_zerodha_fno_universe(*, horizon="INTRADAY", store=None, progress_callback=None):
    """Production read-only Zerodha adapter."""
    from data.providers.zerodha_provider import ZerodhaMarketDataProvider
    provider = ZerodhaMarketDataProvider()
    selected_store = store or InstrumentStore()

    def candles(symbol, exchange, capability, period, interval):
        return provider.get_historical_candles(symbol, period=period, interval=interval,
                                               exchange=exchange, segment_id=capability)

    def quotes(symbols, capability):
        return provider.get_quote(symbols, exchange="NFO", segment_id=capability)

    return scan_fno_universe(selected_store, horizon=horizon, candle_fetcher=candles,
                             quote_fetcher=quotes, progress_callback=progress_callback)
