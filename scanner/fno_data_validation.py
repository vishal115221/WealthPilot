"""Read-only Zerodha NFO data diagnostics.

This path uses only Kite quote and historical-data endpoints. It never places,
modifies or cancels orders and never promotes capability readiness.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

from instruments.models import InstrumentType, Market
from instruments.store import InstrumentStore


DERIVATIVE_INTERVAL = "5minute"
MIN_SCANNER_CANDLES = 55
IST = ZoneInfo("Asia/Kolkata")
INDEX_UNDERLYINGS = frozenset({
    "NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50",
})


def _positive_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) and number > 0 else None


def _check(name, status, message, **details):
    return {"name": name, "status": status, "message": message, **details}


def _is_regular_nse_session(now):
    """Approximate NSE regular hours; exchange holiday calendar is not consulted."""
    local = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
    return local.weekday() < 5 and time(9, 15) <= local.time().replace(tzinfo=None) <= time(15, 30)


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


def _quote_check(quote, *, market_open):
    if not isinstance(quote, dict):
        return "FAIL", "Quote response is missing.", {"quote_present": False}
    last = _positive_number(quote.get("last_price"))
    oi = _positive_number(quote.get("oi"))
    raw_volume = quote.get("volume")
    try:
        volume = float(raw_volume) if raw_volume is not None else None
    except (TypeError, ValueError):
        volume = None
    depth = quote.get("depth") if isinstance(quote.get("depth"), dict) else {}
    buys = depth.get("buy") if isinstance(depth.get("buy"), list) else []
    sells = depth.get("sell") if isinstance(depth.get("sell"), list) else []
    bid = _positive_number(buys[0].get("price")) if buys and isinstance(buys[0], dict) else None
    ask = _positive_number(sells[0].get("price")) if sells and isinstance(sells[0], dict) else None
    metrics = {
        "quote_present": True,
        "raw_last_price": quote.get("last_price"),
        "raw_volume": raw_volume,
        "raw_open_interest": quote.get("oi"),
        "buy_depth_levels": len(buys),
        "sell_depth_levels": len(sells),
        "quote_timestamp": str(quote.get("timestamp") or quote.get("last_trade_time") or ""),
    }
    if last is not None:
        metrics["last_price"] = last
    if volume is not None and isfinite(volume):
        metrics["volume"] = volume
    if oi is not None:
        metrics["open_interest"] = oi
    if last is None:
        return "FAIL", "Last traded price is missing or non-positive.", metrics
    if oi is None:
        return "FAIL", "Open interest is missing or non-positive.", metrics
    if volume is None or not isfinite(volume) or volume < 0:
        return "FAIL", "Traded volume field is missing or invalid.", metrics
    if bid is None or ask is None or ask < bid:
        return "FAIL", "Usable best bid/ask depth is unavailable or crossed.", metrics
    midpoint = (bid + ask) / 2
    spread_pct = ((ask - bid) / midpoint) * 100
    metrics.update({
        "bid": bid,
        "ask": ask,
        "midpoint": round(midpoint, 4),
        "spread_pct": round(spread_pct, 4),
        "ltp_within_bid_ask": bid <= last <= ask,
    })
    if spread_pct > 3:
        return "FAIL", f"Bid/ask spread {spread_pct:.2f}% exceeds the 3% midpoint-based diagnostic threshold.", metrics
    if volume == 0:
        if market_open:
            return "FAIL", "Traded volume is zero during the approximate NSE regular session.", metrics
        return "WARN", (
            "Traded volume is zero outside the approximate NSE regular session; "
            "recheck during market hours. NSE holiday calendar is not applied."
        ), metrics
    return "PASS", "Quote contains positive LTP, volume, OI and valid best bid/ask.", metrics


def _sample_sort_key(item):
    underlying = (item.underlying_symbol or "").upper()
    return (
        0 if underlying in INDEX_UNDERLYINGS else 1,
        item.expiry,
        underlying,
        item.symbol,
    )


def _select_option_samples(items, today, limit, *, underlying_price=None, underlying_symbol=None):
    """Select near-ATM CALL/PUT contracts for the sampled future's underlying."""
    eligible = [
        item for item in items
        if item.expiry is not None and item.expiry >= today
        and item.provider_symbol and item.provider_token
        and str(item.provider_token).isdigit() and item.strike is not None
    ]
    if not eligible:
        return []
    eligible.sort(key=_sample_sort_key)
    if underlying_symbol:
        matching = [
            item for item in eligible
            if (item.underlying_symbol or "").upper() == underlying_symbol.upper()
        ]
        eligible = matching
        if not eligible:
            return []
    else:
        index_items = [
            item for item in eligible
            if (item.underlying_symbol or "").upper() in INDEX_UNDERLYINGS
        ]
        eligible = index_items or eligible
    nearest_expiry = min(item.expiry for item in eligible)
    pool = [item for item in eligible if item.expiry == nearest_expiry]
    if underlying_price is None:
        # No reliable future reference: do not pretend the chain midpoint is ATM.
        return []
    pool.sort(key=lambda item: (
        abs(float(item.strike) - underlying_price),
        0 if getattr(item.option_type, "value", item.option_type) == "CALL" else 1,
        float(item.strike),
        item.symbol,
    ))
    selected = []
    seen_types = set()
    for item in pool:
        option_type = getattr(item.option_type, "value", item.option_type)
        if option_type not in seen_types:
            selected.append(item)
            seen_types.add(option_type)
            if len(selected) >= limit:
                return selected
    for item in pool:
        if item not in selected:
            selected.append(item)
        if len(selected) >= limit:
            break
    return selected


def _quote_ltp(quote):
    return _positive_number(quote.get("last_price")) if isinstance(quote, dict) else None

def validate_zerodha_fno_data(
    kite_client,
    store: InstrumentStore | None = None,
    *,
    now: datetime | None = None,
    history_lookback_days: int = 10,
    max_samples_per_type: int = 1,
    max_option_samples: int = 3,
):
    """Run bounded, read-only NFO diagnostics against stored contracts and Kite."""
    if not hasattr(kite_client, "quote") or not hasattr(kite_client, "historical_data"):
        raise TypeError("kite_client must expose read-only quote() and historical_data() methods.")
    if isinstance(history_lookback_days, bool) or not isinstance(history_lookback_days, int) or history_lookback_days < 1:
        raise ValueError("history_lookback_days must be a positive integer.")
    if isinstance(max_samples_per_type, bool) or not isinstance(max_samples_per_type, int) or max_samples_per_type < 1:
        raise ValueError("max_samples_per_type must be a positive integer.")
    if isinstance(max_option_samples, bool) or not isinstance(max_option_samples, int) or max_option_samples < 1:
        raise ValueError("max_option_samples must be a positive integer.")

    store = store or InstrumentStore()
    now = now or datetime.now(IST)
    local_now = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
    today = local_now.date()
    contracts = store.list_instruments(
        market=Market.INDIA, exchange="NFO", active_only=True
    )
    futures = [item for item in contracts if item.instrument_type == InstrumentType.FUTURE]
    options = [item for item in contracts if item.instrument_type == InstrumentType.OPTION]
    checks = [_check(
        "instrument_catalogue", "PASS" if futures and options else "FAIL",
        f"Found {len(futures)} active futures and {len(options)} active options contracts.",
        futures_count=len(futures), options_count=len(options),
    )]

    expired_count = sum(item.expiry is not None and item.expiry < today for item in contracts)
    metadata_errors = []
    for item in contracts:
        if item.expiry is not None and item.expiry < today:
            continue
        if not item.provider_symbol or not item.provider_token or not str(item.provider_token).isdigit():
            metadata_errors.append(f"{item.symbol}: missing/invalid provider symbol or numeric token")
        if not item.underlying_symbol:
            metadata_errors.append(f"{item.symbol}: missing underlying")
        if item.expiry is None:
            metadata_errors.append(f"{item.symbol}: missing contract expiry")
        if item.lot_size <= 0:
            metadata_errors.append(f"{item.symbol}: invalid lot size")
        if item.instrument_type == InstrumentType.OPTION and (
            item.strike is None or item.option_type is None
        ):
            metadata_errors.append(f"{item.symbol}: incomplete option strike/type")
    metadata_status = "FAIL" if metadata_errors or not contracts else "PASS"
    metadata_message = (
        "; ".join(metadata_errors[:10]) if metadata_errors
        else "Unexpired active contracts have required metadata."
    )
    if expired_count:
        metadata_message += f" Ignored {expired_count} expired active catalogue row(s); refresh/deactivation should be reviewed."
    checks.append(_check(
        "contract_metadata", metadata_status, metadata_message,
        error_count=len(metadata_errors), expired_active_count=expired_count,
    ))

    samples = []
    eligible_futures = [
        item for item in futures
        if item.expiry is not None and item.expiry >= today
        and item.provider_symbol and item.provider_token
        and str(item.provider_token).isdigit()
    ]
    eligible_futures.sort(key=_sample_sort_key)
    future_samples = eligible_futures[:max_samples_per_type]
    samples.extend(("FUTURE", item) for item in future_samples)

    # Quote the first sampled index future first; its LTP anchors option strikes.
    future_quotes = {}
    future_quote_error = None
    reference_future = future_samples[0] if future_samples else None
    if reference_future is not None:
        future_key = f"NFO:{reference_future.provider_symbol}"
        try:
            response = kite_client.quote([future_key]) or {}
            if not isinstance(response, dict):
                raise TypeError("Kite quote() did not return a mapping.")
            future_quotes = response
        except Exception as exc:
            future_quote_error = str(exc)

    reference_quote = future_quotes.get(
        f"NFO:{reference_future.provider_symbol}"
    ) if reference_future is not None else None
    underlying_price = _quote_ltp(reference_quote)
    underlying_symbol = (
        (reference_future.underlying_symbol or "").upper()
        if reference_future is not None else None
    )
    option_samples = _select_option_samples(
        options, today, max_option_samples,
        underlying_price=underlying_price,
        underlying_symbol=underlying_symbol,
    )
    samples.extend(("OPTION", item) for item in option_samples)

    quote_results = dict(future_quotes)
    option_quote_error = None
    if option_samples:
        option_keys = [f"NFO:{item.provider_symbol}" for item in option_samples]
        try:
            response = kite_client.quote(option_keys) or {}
            if not isinstance(response, dict):
                raise TypeError("Kite quote() did not return a mapping.")
            quote_results.update(response)
        except Exception as exc:
            option_quote_error = str(exc)

    requested_symbols = (
        ([f"NFO:{item.provider_symbol}" for item in future_samples])
        + ([f"NFO:{item.provider_symbol}" for item in option_samples])
    )
    missing = [symbol for symbol in requested_symbols if symbol not in quote_results]
    quote_failures = []
    if future_quote_error:
        quote_failures.append(f"Future quote request failed: {future_quote_error}")
    if option_quote_error:
        quote_failures.append(f"Option quote request failed: {option_quote_error}")
    if not reference_future:
        quote_failures.append("No eligible unexpired futures contract available.")
    if reference_future and underlying_price is None:
        quote_failures.append("Sampled future returned no valid LTP; near-ATM option sampling was skipped.")
    if not option_samples:
        quote_failures.append("No option contracts matched the sampled future's underlying and expiry.")
    endpoint_failed = bool(quote_failures or missing)
    endpoint_details = "; ".join(quote_failures)
    if missing:
        endpoint_details += ("; " if endpoint_details else "") + (
            f"Kite response omitted {len(missing)} requested quote(s): {', '.join(missing)}"
        )
    returned_count = len(requested_symbols) - len(missing)
    checks.append(_check(
        "quote_endpoint", "FAIL" if endpoint_failed else "PASS",
        endpoint_details or f"Kite returned {returned_count} of {len(requested_symbols)} requested contract quote(s).",
        requested=len(requested_symbols), returned=returned_count,
        underlying_symbol=underlying_symbol,
        underlying_price=underlying_price,
        option_sampling="NEAR_ATM" if option_samples else "SKIPPED",
    ))

    market_open = _is_regular_nse_session(local_now)
    for kind, item in samples:
        key = f"NFO:{item.provider_symbol}"
        status, message, metrics = _quote_check(
            quote_results.get(key), market_open=market_open
        )
        if kind == "OPTION":
            metrics["underlying_price"] = underlying_price
            metrics["underlying_symbol"] = underlying_symbol
        checks.append(_check(
            f"{kind.lower()}_quote:{item.symbol}", status, message,
            **metrics,
        ))

    from_date = local_now - timedelta(days=history_lookback_days)
    for kind, item in samples:
        try:
            rows = kite_client.historical_data(
                instrument_token=int(item.provider_token),
                from_date=from_date,
                to_date=local_now,
                interval=DERIVATIVE_INTERVAL,
                continuous=False,
                oi=True,
            )
            ok, count, latest, message = _validate_candles(rows)
            checks.append(_check(
                f"{kind.lower()}_historical:{item.symbol}",
                "PASS" if ok else "FAIL", message,
                valid_candles=count, latest_candle=latest,
                instrument_token=item.provider_token,
                requested_from=from_date.isoformat(),
                requested_to=local_now.isoformat(),
                interval=DERIVATIVE_INTERVAL,
                returned_rows=len(rows) if isinstance(rows, list) else None,
                response_type=type(rows).__name__,
            ))
        except Exception as exc:
            checks.append(_check(
                f"{kind.lower()}_historical:{item.symbol}", "FAIL",
                f"Kite historical-data request failed: {exc}",
                instrument_token=item.provider_token,
                requested_from=from_date.isoformat(),
                requested_to=local_now.isoformat(),
                interval=DERIVATIVE_INTERVAL,
            ))

    failures = sum(check["status"] == "FAIL" for check in checks)
    warnings = sum(check["status"] == "WARN" for check in checks)
    return {
        "status": "FAIL" if failures or not samples else ("WARN" if warnings else "PASS"),
        "checks": checks,
        "summary": {
            "total_checks": len(checks),
            "passed": sum(check["status"] == "PASS" for check in checks),
            "warnings": warnings,
            "failed": failures,
            "expired_active_contracts": expired_count,
            "sampled_futures": sum(kind == "FUTURE" for kind, _ in samples),
            "sampled_options": sum(kind == "OPTION" for kind, _ in samples),
            "approximate_nse_session": market_open,
        },
        "research_only": True,
        "read_only": True,
        "capability_readiness_changed": False,
        "message": (
            "Diagnostics only. A passing result does not promote F&O capabilities "
            "to PAPER_READY and does not authorize paper or live orders. "
            "Session detection uses weekdays and NSE clock hours, not the exchange holiday calendar."
        ),
    }
