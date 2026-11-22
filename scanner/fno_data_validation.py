"""Read-only Zerodha NFO data diagnostics.

This module deliberately uses only Kite's instrument, quote and historical-data
endpoints. It does not place, modify or cancel orders and it does not promote
capability readiness. It exists so NFO data can be validated while normal
NFO provider access remains fail-closed behind the capability registry.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from math import isfinite

from instruments.models import InstrumentType, Market
from instruments.store import InstrumentStore


DERIVATIVE_INTERVAL = "5minute"
MIN_SCANNER_CANDLES = 55


def _positive_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) and number > 0 else None


def _check(name, status, message, **details):
    return {"name": name, "status": status, "message": message, **details}


def _validate_candles(rows):
    if not isinstance(rows, list) or not rows:
        return False, 0, None, "No historical candles returned."
    required = {"date", "open", "high", "low", "close", "volume"}
    valid = []
    for row in rows:
        if not isinstance(row, dict) or not required.issubset(row):
            continue
        values = [_positive_number(row.get(key)) for key in ("open", "high", "low", "close")]
        if any(value is None for value in values):
            continue
        open_price, high, low, close = values
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            continue
        try:
            volume = float(row.get("volume"))
        except (TypeError, ValueError):
            continue
        if not isfinite(volume) or volume < 0:
            continue
        valid.append(row)
    latest = valid[-1].get("date") if valid else None
    return len(valid) >= MIN_SCANNER_CANDLES, len(valid), str(latest) if latest is not None else None, (
        "Historical candles meet the scanner's minimum 55 valid rows."
        if len(valid) >= MIN_SCANNER_CANDLES
        else f"Only {len(valid)} valid candles; scanner requires {MIN_SCANNER_CANDLES}."
    )


def _quote_check(quote):
    if not isinstance(quote, dict):
        return False, "Quote response is missing."
    last = _positive_number(quote.get("last_price"))
    volume = _positive_number(quote.get("volume"))
    oi = _positive_number(quote.get("oi"))
    depth = quote.get("depth") if isinstance(quote.get("depth"), dict) else {}
    buys = depth.get("buy") if isinstance(depth.get("buy"), list) else []
    sells = depth.get("sell") if isinstance(depth.get("sell"), list) else []
    bid = _positive_number(buys[0].get("price")) if buys and isinstance(buys[0], dict) else None
    ask = _positive_number(sells[0].get("price")) if sells and isinstance(sells[0], dict) else None
    if last is None:
        return False, "Last traded price is missing or non-positive."
    if volume is None or oi is None:
        return False, "Quote is missing positive traded volume or open interest."
    if bid is None or ask is None or ask < bid:
        return False, "Usable best bid/ask depth is unavailable."
    spread_pct = ((ask - bid) / last) * 100
    return True, "Quote contains LTP, volume, OI and valid best bid/ask.", {
        "last_price": last, "volume": volume, "open_interest": oi,
        "bid": bid, "ask": ask, "spread_pct": round(spread_pct, 4),
    }


def validate_zerodha_fno_data(
    kite_client,
    store: InstrumentStore | None = None,
    *,
    now: datetime | None = None,
    history_lookback_days: int = 10,
    max_samples_per_type: int = 1,
):
    """Run bounded, read-only NFO diagnostics against stored contracts and Kite.

    The function does not use the normal ZerodhaMarketDataProvider because
    that provider correctly blocks NFO calls until the corresponding capability
    reaches PAPER_READY. This diagnostic path is intentionally narrow and
    cannot be used by the scanner or execution layer.
    """
    if not hasattr(kite_client, "quote") or not hasattr(kite_client, "historical_data"):
        raise TypeError("kite_client must expose read-only quote() and historical_data() methods.")
    if isinstance(history_lookback_days, bool) or not isinstance(history_lookback_days, int) or history_lookback_days < 1:
        raise ValueError("history_lookback_days must be a positive integer.")
    if isinstance(max_samples_per_type, bool) or not isinstance(max_samples_per_type, int) or max_samples_per_type < 1:
        raise ValueError("max_samples_per_type must be a positive integer.")

    store = store or InstrumentStore()
    now = now or datetime.now().astimezone()
    today = now.date()
    contracts = store.list_instruments(
        market=Market.INDIA, exchange="NFO", active_only=True
    )
    futures = [item for item in contracts if item.instrument_type == InstrumentType.FUTURE]
    options = [item for item in contracts if item.instrument_type == InstrumentType.OPTION]
    checks = []

    checks.append(_check(
        "instrument_catalogue",
        "PASS" if futures and options else "FAIL",
        f"Found {len(futures)} active futures and {len(options)} active options contracts.",
        futures_count=len(futures), options_count=len(options),
    ))

    metadata_errors = []
    for item in contracts:
        if not item.provider_symbol or not item.provider_token or not str(item.provider_token).isdigit():
            metadata_errors.append(f"{item.symbol}: missing/invalid provider symbol or numeric token")
        if not item.underlying_symbol:
            metadata_errors.append(f"{item.symbol}: missing underlying")
        if item.expiry is None or item.expiry < today:
            metadata_errors.append(f"{item.symbol}: missing or expired contract expiry")
        if item.lot_size <= 0:
            metadata_errors.append(f"{item.symbol}: invalid lot size")
        if item.instrument_type == InstrumentType.OPTION and (
            item.strike is None or item.option_type is None
        ):
            metadata_errors.append(f"{item.symbol}: incomplete option strike/type")
    checks.append(_check(
        "contract_metadata",
        "PASS" if contracts and not metadata_errors else "FAIL",
        "All active NFO contracts have required metadata."
        if contracts and not metadata_errors
        else ("No active NFO contracts are stored." if not contracts else "; ".join(metadata_errors[:10])),
        error_count=len(metadata_errors),
    ))

    samples = []
    for kind, items in (("FUTURE", futures), ("OPTION", options)):
        eligible = [
            item for item in items
            if item.expiry is not None and item.expiry >= today
            and item.provider_symbol and item.provider_token
            and str(item.provider_token).isdigit()
        ]
        eligible.sort(key=lambda item: (item.expiry, item.underlying_symbol or "", item.symbol))
        samples.extend((kind, item) for item in eligible[:max_samples_per_type])

    quote_results = {}
    if samples:
        symbols = [f"NFO:{item.provider_symbol}" for _, item in samples]
        try:
            quote_results = kite_client.quote(symbols) or {}
            if not isinstance(quote_results, dict):
                raise TypeError("Kite quote() did not return a mapping.")
            checks.append(_check(
                "quote_endpoint", "PASS",
                f"Kite returned a quote response for {len(quote_results)} requested contract(s).",
                requested=len(symbols), returned=len(quote_results),
            ))
        except Exception as exc:
            checks.append(_check("quote_endpoint", "FAIL", f"Kite quote request failed: {exc}"))
    else:
        checks.append(_check("quote_endpoint", "FAIL", "No eligible unexpired contracts available to quote."))

    for kind, item in samples:
        key = f"NFO:{item.provider_symbol}"
        ok, message, *metrics = _quote_check(quote_results.get(key))
        checks.append(_check(
            f"{kind.lower()}_quote:{item.symbol}",
            "PASS" if ok else "FAIL",
            message,
            **(metrics[0] if metrics else {}),
        ))

    candle_failures = []
    from_date = now - timedelta(days=history_lookback_days)
    for kind, item in samples:
        try:
            rows = kite_client.historical_data(
                instrument_token=int(item.provider_token),
                from_date=from_date,
                to_date=now,
                interval=DERIVATIVE_INTERVAL,
                continuous=False,
                oi=True,
            )
            ok, count, latest, message = _validate_candles(rows)
            checks.append(_check(
                f"{kind.lower()}_historical:{item.symbol}",
                "PASS" if ok else "FAIL",
                message,
                valid_candles=count,
                latest_candle=latest,
            ))
            if not ok:
                candle_failures.append(item.symbol)
        except Exception as exc:
            candle_failures.append(item.symbol)
            checks.append(_check(
                f"{kind.lower()}_historical:{item.symbol}", "FAIL",
                f"Kite historical-data request failed: {exc}",
            ))

    failures = sum(check["status"] == "FAIL" for check in checks)
    warnings = sum(check["status"] == "WARN" for check in checks)
    return {
        "status": "PASS" if failures == 0 and samples else "FAIL",
        "checks": checks,
        "summary": {
            "total_checks": len(checks),
            "passed": sum(check["status"] == "PASS" for check in checks),
            "warnings": warnings,
            "failed": failures,
            "sampled_futures": sum(kind == "FUTURE" for kind, _ in samples),
            "sampled_options": sum(kind == "OPTION" for kind, _ in samples),
        },
        "research_only": True,
        "read_only": True,
        "capability_readiness_changed": False,
        "message": (
            "Diagnostics only. A passing result does not promote F&O capabilities "
            "to PAPER_READY and does not authorize paper or live orders."
        ),
    }
