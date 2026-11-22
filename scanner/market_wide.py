"""Market-wide NSE cash-equity discovery using Zerodha quote snapshots.

The broad universe is screened with batched quote snapshots. Only the most
liquid, actively moving candidates are sent to the existing multi-timeframe
historical-candle analyst. This is research-only and never places orders.
"""
from __future__ import annotations

from math import isfinite

from config.capabilities import require_capability
from scanner.automated_intraday import scan_intraday_universe


QUOTE_BATCH_SIZE = 200
MAX_DEEP_ANALYSIS = 25


def _field_number(row, key, default=0.0):
    try:
        value = float(row.get(key, default))
    except (TypeError, ValueError):
        return default
    return value if isfinite(value) else default


def _quote_key(instrument):
    return f"{instrument.exchange}:{instrument.symbol}"


def screen_nse_cash_universe(instruments, *, quote_provider, max_candidates=MAX_DEEP_ANALYSIS):
    """Screen every supplied active NSE cash equity with batched Kite quotes.

    Returns a liquidity/movement-ranked shortlist and coverage diagnostics.
    The instrument list must come from the refreshed Zerodha instrument master.
    """
    require_capability("strategy.intraday")
    require_capability("segment.nse_cash")
    if isinstance(max_candidates, bool) or not isinstance(max_candidates, int):
        raise ValueError("max_candidates must be an integer.")
    if not 1 <= max_candidates <= MAX_DEEP_ANALYSIS:
        raise ValueError(f"max_candidates must be between 1 and {MAX_DEEP_ANALYSIS}.")

    universe = [
        item for item in instruments
        if getattr(item, "active", False)
        and getattr(item, "exchange", "").upper() == "NSE"
        and getattr(item, "segment", "").upper() == "CASH"
        and getattr(getattr(item, "instrument_type", None), "value", None) == "SPOT"
        and getattr(getattr(item, "asset_class", None), "value", None) == "EQUITY"
    ]
    if not universe:
        raise ValueError("No active NSE cash-equity instruments found. Refresh the Zerodha NSE catalogue first.")

    ranked = []
    quote_errors = []
    for offset in range(0, len(universe), QUOTE_BATCH_SIZE):
        batch = universe[offset:offset + QUOTE_BATCH_SIZE]
        keys = [_quote_key(item) for item in batch]
        try:
            quotes = quote_provider.get_quote([item.symbol for item in batch], exchange="NSE")
        except Exception as exc:
            quote_errors.append({"batch_start": offset, "error": str(exc), "count": len(batch)})
            continue
        for instrument in batch:
            key = _quote_key(instrument)
            quote = quotes.get(key) if isinstance(quotes, dict) else None
            if not isinstance(quote, dict):
                continue
            last = _field_number(quote, "last_price")
            volume = _field_number(quote, "volume")
            ohlc = quote.get("ohlc") if isinstance(quote.get("ohlc"), dict) else {}
            previous_close = _field_number(ohlc, "close")
            if last <= 0 or volume <= 0 or previous_close <= 0:
                continue
            change_pct = ((last - previous_close) / previous_close) * 100.0
            turnover = last * volume
            ranked.append({
                "symbol": instrument.symbol,
                "last_price": round(last, 2),
                "previous_close": round(previous_close, 2),
                "change_pct": round(change_pct, 2),
                "volume": int(volume),
                "turnover_estimate": round(turnover, 2),
                "quote_timestamp": str(quote.get("timestamp") or quote.get("last_trade_time") or ""),
                "instrument_token": instrument.provider_token,
                "_liquidity": turnover,
                "_movement": abs(change_pct),
            })

    ranked.sort(key=lambda row: (row["_liquidity"], row["_movement"]), reverse=True)
    shortlist = ranked[:max_candidates]
    for row in shortlist:
        row.pop("_liquidity", None)
        row.pop("_movement", None)

    return {
        "universe_count": len(universe),
        "quotes_valid_count": len(ranked),
        "quote_error_batches": quote_errors,
        "shortlist": shortlist,
        "shortlist_count": len(shortlist),
        "quote_source": "Zerodha Kite quote snapshots",
        "research_only": True,
    }


def run_market_wide_intraday_scan(instruments, *, quote_provider=None, max_candidates=MAX_DEEP_ANALYSIS):
    """Discover NSE cash candidates broadly, then analyse up to 25 with OHLCV."""
    require_capability("strategy.intraday")
    require_capability("segment.nse_cash")
    if quote_provider is None:
        from data.providers.zerodha_provider import ZerodhaMarketDataProvider
        quote_provider = ZerodhaMarketDataProvider()
    discovery = screen_nse_cash_universe(
        instruments, quote_provider=quote_provider, max_candidates=max_candidates
    )
    if not discovery["shortlist"]:
        discovery["analysis_results"] = []
        discovery["status"] = "NO_VALID_QUOTES"
        return discovery

    candle_results = scan_intraday_universe(
        [row["symbol"] for row in discovery["shortlist"]]
    )
    quote_by_symbol = {row["symbol"]: row for row in discovery["shortlist"]}
    for result in candle_results:
        quote = quote_by_symbol.get(result.get("symbol", "").removesuffix(".NS"), {})
        result["quote_last_price"] = quote.get("last_price")
        result["quote_change_pct"] = quote.get("change_pct")
        result["quote_turnover_estimate"] = quote.get("turnover_estimate")
        result["quote_timestamp"] = quote.get("quote_timestamp")
        result["data_source"] = "Zerodha Kite quotes + historical candles"
    discovery["analysis_results"] = candle_results
    discovery["status"] = "COMPLETED"
    return discovery
