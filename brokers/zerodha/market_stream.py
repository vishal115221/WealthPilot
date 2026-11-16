"""Read-only Zerodha KiteTicker stream helpers.

Callbacks expose ticks to the caller. No order API is used here.
"""
from __future__ import annotations

from brokers.zerodha.client import get_authenticated_client
from brokers.zerodha.config import API_KEY
from brokers.zerodha.session_store import load_session


def create_market_stream(
    instrument_tokens: list[int],
    *,
    on_ticks,
    on_connect=None,
    on_close=None,
    on_error=None,
    on_reconnect=None,
    on_noreconnect=None,
    ticker_factory=None,
    reconnect=True,
    reconnect_max_tries=50,
    reconnect_max_delay=60,
):
    """Create and configure a KiteTicker; caller controls its run lifecycle."""
    if not instrument_tokens:
        raise ValueError("Provide at least one instrument token.")
    if any(isinstance(token, bool) or not isinstance(token, int) or token <= 0
           for token in instrument_tokens):
        raise ValueError("Instrument tokens must be positive integers.")

    # Validate that a local authenticated session exists before opening a stream.
    get_authenticated_client()
    session = load_session()
    if ticker_factory is None:
        from kiteconnect import KiteTicker
        ticker_factory = KiteTicker

    ticker = ticker_factory(
        API_KEY,
        session["access_token"],
        reconnect=reconnect,
        reconnect_max_tries=reconnect_max_tries,
        reconnect_max_delay=reconnect_max_delay,
    )
    ticker.on_ticks = lambda ws, ticks: on_ticks(ticks)
    if on_connect is not None:
        ticker.on_connect = lambda ws, response: on_connect(response)
    if on_close is not None:
        ticker.on_close = lambda ws, code, reason: on_close(code, reason)
    if on_error is not None:
        ticker.on_error = lambda ws, code, reason: on_error(code, reason)
    if on_reconnect is not None:
        ticker.on_reconnect = lambda ws, attempt: on_reconnect(attempt)
    if on_noreconnect is not None:
        ticker.on_noreconnect = lambda ws: on_noreconnect()

    def subscribe(ws, response):
        ws.subscribe(instrument_tokens)
        ws.set_mode(ws.MODE_FULL, instrument_tokens)

    # Install the subscription callback after caller's optional connect callback.
    if on_connect is None:
        ticker.on_connect = subscribe
    else:
        def connected(ws, response):
            on_connect(response)
            subscribe(ws, response)
        ticker.on_connect = connected
    return ticker
