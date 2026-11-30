"""Zerodha Kite Connect market-data provider.

Read-only data access only: this module does not place, modify, or cancel orders.
"""
from __future__ import annotations

from datetime import date, datetime, time as datetime_time, timedelta
import re
import time
import threading
from zoneinfo import ZoneInfo
from typing import Any

import pandas as pd

from brokers.zerodha.client import get_authenticated_client
from data.normalizer import normalize_ohlcv
from config.capabilities import require_capabilities


IST = ZoneInfo("Asia/Kolkata")


KITE_INTERVALS = {
    "1m": "minute",
    "minute": "minute",
    "3m": "3minute",
    "3minute": "3minute",
    "5m": "5minute",
    "5minute": "5minute",
    "10m": "10minute",
    "10minute": "10minute",
    "15m": "15minute",
    "15minute": "15minute",
    "30m": "30minute",
    "30minute": "30minute",
    "60m": "60minute",
    "60minute": "60minute",
    "1d": "day",
    "day": "day",
}


def _as_ist_datetime(value: date | datetime, *, end: bool) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, datetime_time.max if end else datetime_time.min)
    else:
        raise TypeError("Historical date values must be date or datetime instances.")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=IST)
    return parsed.astimezone(IST)


def _exchange_symbol(symbol: str, exchange: str = "NSE") -> str:
    value = str(symbol).strip().upper()
    if not value:
        raise ValueError("A trading symbol is required.")
    if ":" in value:
        supplied_exchange, trading_symbol = value.split(":", 1)
        return f"{supplied_exchange}:{trading_symbol}"
    if value.endswith(".NS"):
        value = value[:-3]
    return f"{exchange.upper()}:{value}"


def _require_exchange_capability(
    exchange: str,
    *,
    segment_id: str | None = None,
    capability_db_path=None,
):
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    normalized_exchange = str(exchange).strip().upper()
    if normalized_exchange == "NSE":
        selected_segment = segment_id or "segment.nse_cash"
        if selected_segment not in {
            "segment.nse_cash", "segment.nfo_futures", "segment.nfo_options"
        }:
            raise ValueError("Unsupported capability segment for NSE market data.")
        require_capabilities(
            ("market.india", "exchange.nse", selected_segment),
            **capability_kwargs,
        )
    elif normalized_exchange == "NFO":
        if segment_id not in {"segment.nfo_futures", "segment.nfo_options"}:
            raise ValueError(
                "NFO market data requires an explicit futures or options segment."
            )
        require_capabilities(
            ("market.india", "exchange.nse", segment_id),
            **capability_kwargs,
        )
    elif normalized_exchange == "BSE":
        require_capabilities(("market.india", "exchange.bse"), **capability_kwargs)
    elif normalized_exchange == "MCX":
        require_capabilities(("market.india", "exchange.mcx"), **capability_kwargs)
    else:
        raise ValueError(
            f"Market data for {normalized_exchange} is not supported by the current Zerodha capability configuration."
        )


class ZerodhaMarketDataProvider:
    """Read-only Kite Connect quotes, instruments and historical candles."""

    name = "zerodha_kite"
    # Shared across provider instances and worker threads in this process.
    # Reserve request start slots under a lock, but do not hold the lock while
    # the HTTP request is in flight: bounded workers can overlap network waits.
    _historical_rate_lock = threading.Lock()
    _historical_next_call_at = 0.0

    def __init__(self, kite=None, *, historical_min_interval=0.35,
                 historical_max_retries=2, retry_base_delay=1.0):
        # Injection is supported for tests. Production uses the saved daily session.
        if historical_max_retries < 0 or historical_min_interval < 0 or retry_base_delay < 0:
            raise ValueError("Historical pacing and retry settings cannot be negative.")
        self.kite = kite if kite is not None else get_authenticated_client()
        self._instrument_cache: dict[str | None, pd.DataFrame] = {}
        self.historical_min_interval = float(historical_min_interval)
        self.historical_max_retries = int(historical_max_retries)
        self.retry_base_delay = float(retry_base_delay)

    @staticmethod
    def _is_retryable_historical_error(exc: Exception) -> bool:
        """Retry transient transport/server/rate-limit failures, never bad requests."""
        status = getattr(exc, "status_code", None)
        if status == 429 or (isinstance(status, int) and 500 <= status < 600):
            return True
        if isinstance(exc, (TimeoutError, ConnectionError)):
            return True
        name = type(exc).__name__.lower()
        if any(token in name for token in ("network", "timeout", "connection")):
            return True
        message = str(exc).lower()
        return any(token in message for token in (
            "too many requests", "rate limit", "ratelimit", "temporarily unavailable",
            "service unavailable", "gateway timeout",
        ))

    def _historical_data_with_retry(self, **kwargs):
        """Apply bounded exponential backoff to transient historical-data failures."""
        for attempt in range(self.historical_max_retries + 1):
            # Reserve a globally paced request-start slot. The lock is released
            # before network I/O so requests from different worker clients can
            # overlap without exceeding the configured start cadence.
            if self.historical_min_interval > 0:
                with self._historical_rate_lock:
                    now = time.monotonic()
                    wait_for = max(0.0, self._historical_next_call_at - now)
                    if wait_for:
                        time.sleep(wait_for)
                    request_started_at = time.monotonic()
                    type(self)._historical_next_call_at = (
                        request_started_at + self.historical_min_interval
                    )
            try:
                return self.kite.historical_data(**kwargs)
            except Exception as exc:
                if attempt >= self.historical_max_retries or not self._is_retryable_historical_error(exc):
                    raise
                time.sleep(self.retry_base_delay * (2 ** attempt))

    def get_quote(
        self, symbols: list[str], *, exchange: str = "NSE",
        capability_db_path=None, segment_id: str | None = None,
    ) -> dict:
        if not symbols:
            raise ValueError("Provide at least one trading symbol.")
        # All symbols in a normal batch share one exchange/segment policy.
        # Validate once per distinct exchange, not once per symbol.
        effective_exchanges = {
            str(symbol).split(":", 1)[0].upper()
            if ":" in str(symbol) else str(exchange).upper()
            for symbol in symbols
        }
        for effective_exchange in effective_exchanges:
            _require_exchange_capability(
                effective_exchange, segment_id=segment_id,
                capability_db_path=capability_db_path,
            )
        instruments = [_exchange_symbol(symbol, exchange) for symbol in symbols]
        return self.kite.quote(instruments)

    def get_quotes_batched(
        self,
        symbols: list[str],
        *,
        exchange: str = "NSE",
        batch_size: int = 500,
        capability_db_path=None,
        segment_id: str | None = None,
        progress_callback=None,
    ) -> dict:
        """Fetch full quote snapshots in bounded Kite batches.

        Returns every successful quote plus explicit batch failures. A partial
        response is never presented as a complete universe screen.
        """
        if not isinstance(symbols, list) or not symbols:
            raise ValueError("Provide a non-empty list of trading symbols.")
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= 500:
            raise ValueError("batch_size must be an integer between 1 and 500.")

        normalized = []
        seen = set()
        effective_exchanges = {
            str(symbol).split(":", 1)[0].upper()
            if ":" in str(symbol) else str(exchange).upper()
            for symbol in symbols
        }
        for effective_exchange in effective_exchanges:
            _require_exchange_capability(
                effective_exchange, segment_id=segment_id,
                capability_db_path=capability_db_path,
            )
        for symbol in symbols:
            qualified = _exchange_symbol(symbol, exchange)
            if qualified not in seen:
                seen.add(qualified)
                normalized.append(qualified)

        quotes = {}
        errors = []
        batches = [normalized[i:i + batch_size] for i in range(0, len(normalized), batch_size)]
        for batch_index, batch in enumerate(batches, start=1):
            batch_error = None
            try:
                response = self.kite.quote(batch)
                if not isinstance(response, dict):
                    raise TypeError("Kite quote response must be a dictionary.")
                quotes.update(response)
                missing = [item for item in batch if item not in response]
                if missing:
                    errors.append({
                        "batch": batch_index,
                        "symbols": missing,
                        "error": "Quote response omitted requested instruments.",
                    })
            except Exception as exc:
                batch_error = f"{type(exc).__name__}: {str(exc)[:240]}"
                errors.append({
                    "batch": batch_index,
                    "symbols": list(batch),
                    "error": batch_error,
                })
            if progress_callback is not None:
                progress_callback({
                    "stage": "QUOTE_SCREEN",
                    "completed": min(batch_index * batch_size, len(normalized)),
                    "total": len(normalized),
                    "batch": batch_index,
                    "batch_total": len(batches),
                    "batch_size": len(batch),
                    "quotes_received": len(quotes),
                    "batch_error": batch_error,
                })

        return {
            "quotes": quotes,
            "requested_count": len(normalized),
            "quoted_count": len(quotes),
            "batch_count": len(batches),
            "batch_errors": errors,
            "complete": not errors and len(quotes) == len(normalized),
        }

    def get_ltp(
        self, symbols: list[str], *, exchange: str = "NSE",
        capability_db_path=None, segment_id: str | None = None,
    ) -> dict:
        if not symbols:
            raise ValueError("Provide at least one trading symbol.")
        for symbol in symbols:
            effective_exchange = (
                str(symbol).split(":", 1)[0]
                if ":" in str(symbol) else exchange
            )
            _require_exchange_capability(
                effective_exchange, segment_id=segment_id,
                capability_db_path=capability_db_path,
            )
        instruments = [_exchange_symbol(symbol, exchange) for symbol in symbols]
        return self.kite.ltp(instruments)

    def get_instruments(self, exchange: str | None = None) -> pd.DataFrame:
        if exchange not in self._instrument_cache:
            rows = self.kite.instruments(exchange) if exchange else self.kite.instruments()
            frame = pd.DataFrame(rows)
            if frame.empty:
                raise ValueError("Zerodha returned an empty instrument master.")
            self._instrument_cache[exchange] = frame
        return self._instrument_cache[exchange].copy()

    def resolve_instrument_token(
        self, symbol: str, *, exchange: str = "NSE",
        capability_db_path=None, segment_id: str | None = None,
    ) -> int:
        effective_exchange = (
            str(symbol).split(":", 1)[0]
            if ":" in str(symbol) else exchange
        )
        _require_exchange_capability(
            effective_exchange, segment_id=segment_id,
            capability_db_path=capability_db_path,
        )
        trading_symbol = _exchange_symbol(symbol, effective_exchange).split(":", 1)[1]
        instruments = self.get_instruments(effective_exchange)
        matches = instruments.loc[
            instruments["tradingsymbol"].astype(str).str.upper() == trading_symbol
        ]
        if matches.empty:
            raise LookupError(f"Instrument not found: {effective_exchange.upper()}:{trading_symbol}")
        if len(matches) > 1:
            raise LookupError(
                f"Multiple instruments match {effective_exchange.upper()}:{trading_symbol}; "
                "resolve the exact contract instead."
            )
        return int(matches.iloc[0]["instrument_token"])

    def get_historical_candles(
        self,
        symbol: str,
        *,
        from_date: date | datetime | None = None,
        to_date: date | datetime | None = None,
        period: str | None = None,
        interval: str = "5m",
        exchange: str = "NSE",
        oi: bool = False,
        capability_db_path=None,
        segment_id: str | None = None,
        instrument_token: int | None = None,
    ) -> pd.DataFrame:
        """Fetch historical candles using explicit dates or a period such as 5y.

        Period support makes this provider compatible with Strategy Lab's
        provider interface. Kite timestamps are exchange-local (Asia/Kolkata).
        """
        effective_exchange = (
            str(symbol).split(":", 1)[0]
            if ":" in str(symbol) else exchange
        )
        _require_exchange_capability(
            effective_exchange, segment_id=segment_id,
            capability_db_path=capability_db_path,
        )

        if interval not in KITE_INTERVALS:
            raise ValueError(
                f"Unsupported Kite interval. Choose one of: {', '.join(KITE_INTERVALS)}"
            )
        if (from_date is None) != (to_date is None):
            raise ValueError("Provide both from_date and to_date, or neither.")
        if from_date is None:
            if not period or not isinstance(period, str):
                raise ValueError("Provide explicit dates or a period such as '5y'.")
            match = re.fullmatch(r"\s*(\d+)\s*(d|mo|y)\s*", period.lower())
            if not match or int(match.group(1)) < 1:
                raise ValueError("Unsupported period. Use a positive number followed by d, mo or y.")
            amount, unit = int(match.group(1)), match.group(2)
            end_dt = datetime.now(IST)
            if unit == "d":
                start_dt = end_dt - timedelta(days=amount)
            elif unit == "mo":
                start_dt = end_dt - timedelta(days=30 * amount)
            else:
                start_dt = end_dt - timedelta(days=365 * amount)
            from_date, to_date = start_dt, end_dt
        else:
            from_date = _as_ist_datetime(from_date, end=False)
            to_date = _as_ist_datetime(to_date, end=True)
        if from_date > to_date:
            raise ValueError("from_date must be on or before to_date.")
        if instrument_token is None:
            token = self.resolve_instrument_token(
                symbol,
                exchange=effective_exchange,
                capability_db_path=capability_db_path,
                segment_id=segment_id,
            )
        else:
            if isinstance(instrument_token, bool) or not isinstance(instrument_token, int) or instrument_token <= 0:
                raise ValueError("instrument_token must be a positive integer.")
            token = instrument_token
        kite_interval = KITE_INTERVALS[interval]
        max_chunk_days = {
            "minute": 25,
            "3minute": 80,
            "5minute": 80,
            "10minute": 80,
            "15minute": 170,
            "30minute": 170,
            "60minute": 350,
            "day": 1800,
        }[kite_interval]
        chunks = []
        chunk_start = from_date
        while chunk_start <= to_date:
            chunk_end = min(chunk_start + timedelta(days=max_chunk_days), to_date)
            rows = self._historical_data_with_retry(
                instrument_token=token,
                from_date=chunk_start,
                to_date=chunk_end,
                interval=kite_interval,
                continuous=False,
                oi=oi,
            )
            if rows:
                chunks.extend(rows)
            if chunk_end >= to_date:
                break
            # Keep the boundary candle in both chunks; normalization deduplicates
            # it safely and avoids gaps at the edge of an inclusive API range.
            chunk_start = chunk_end
        if not chunks:
            raise ValueError(f"No Zerodha historical candles returned for {symbol}.")
        frame = pd.DataFrame(chunks)
        required = {"date", "open", "high", "low", "close", "volume"}
        missing = required.difference(frame.columns)
        if missing:
            raise ValueError(f"Zerodha candles missing fields: {sorted(missing)}")
        frame = frame.rename(
            columns={
                "date": "Date",
                "open": "Open",
                "high": "High",
                "low": "Low",
                "close": "Close",
                "volume": "Volume",
            }
        ).set_index("Date")
        return normalize_ohlcv(frame, symbol=symbol)

    def get_recent_candles(
        self,
        symbol: str,
        *,
        lookback_days: int = 5,
        interval: str = "5m",
        exchange: str = "NSE",
        oi: bool = False,
    ) -> pd.DataFrame:
        if isinstance(lookback_days, bool) or lookback_days < 1:
            raise ValueError("lookback_days must be a positive integer.")
        end = datetime.now().astimezone()
        start = end - timedelta(days=lookback_days)
        return self.get_historical_candles(
            symbol,
            from_date=start,
            to_date=end,
            interval=interval,
            exchange=exchange,
            oi=oi,
        )
