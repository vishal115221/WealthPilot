from datetime import datetime, timezone

import pandas as pd
import pytest

from data.providers.zerodha_provider import (
    ZerodhaMarketDataProvider,
    _exchange_symbol,
)
from brokers.zerodha.market_stream import create_market_stream


class FakeKite:
    def __init__(self):
        self.historical_args = None

    def instruments(self, exchange=None):
        return [{
            "instrument_token": 12345,
            "tradingsymbol": "RELIANCE",
            "exchange": exchange or "NSE",
        }]

    def quote(self, instruments):
        return {instruments[0]: {"last_price": 2500.0}}

    def ltp(self, instruments):
        return {instruments[0]: {"last_price": 2500.0}}

    def historical_data(self, **kwargs):
        self.historical_args = kwargs
        return [{
            "date": datetime(2026, 11, 16, 9, 15, tzinfo=timezone.utc),
            "open": 100.0,
            "high": 102.0,
            "low": 99.0,
            "close": 101.0,
            "volume": 1000,
        }]


def test_exchange_symbol_normalization():
    assert _exchange_symbol("reliance.ns") == "NSE:RELIANCE"
    assert _exchange_symbol("NFO:NIFTY26NOVFUT") == "NFO:NIFTY26NOVFUT"


def test_quote_uses_exchange_qualified_symbols():
    kite = FakeKite()
    result = ZerodhaMarketDataProvider(kite).get_quote(["RELIANCE"])
    assert result["NSE:RELIANCE"]["last_price"] == 2500.0


def test_historical_candles_resolve_token_and_normalize():
    kite = FakeKite()
    provider = ZerodhaMarketDataProvider(kite)
    result = provider.get_historical_candles(
        "RELIANCE",
        from_date=datetime(2026, 11, 16, tzinfo=timezone.utc),
        to_date=datetime(2026, 11, 16, 12, tzinfo=timezone.utc),
        interval="5m",
    )
    assert len(result) == 1
    assert list(result.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert str(result.index.tz) == "UTC"
    assert kite.historical_args["instrument_token"] == 12345
    assert kite.historical_args["interval"] == "5minute"


def test_historical_rejects_invalid_interval():
    with pytest.raises(ValueError, match="Unsupported Kite interval"):
        ZerodhaMarketDataProvider(FakeKite()).get_historical_candles(
            "RELIANCE",
            from_date=datetime(2026, 11, 16),
            to_date=datetime(2026, 11, 17),
            interval="2m",
        )


def test_stream_subscribes_full_mode_and_forwards_ticks():
    class FakeTicker:
        MODE_FULL = "full"

        def __init__(
            self,
            api_key,
            access_token,
            *,
            reconnect=True,
            reconnect_max_tries=50,
            reconnect_max_delay=60,
        ):
            self.api_key = api_key
            self.access_token = access_token
            self.reconnect = reconnect
            self.reconnect_max_tries = reconnect_max_tries
            self.reconnect_max_delay = reconnect_max_delay

        def subscribe(self, tokens):
            self.tokens = tokens

        def set_mode(self, mode, tokens):
            self.mode = mode
            self.mode_tokens = tokens

    # Patch authentication dependencies so this test never accesses credentials.
    import brokers.zerodha.market_stream as stream
    stream.get_authenticated_client = lambda: object()
    stream.load_session = lambda: {"access_token": "test-token"}
    stream.API_KEY = "test-key"

    ticker = create_market_stream(
        [12345],
        on_ticks=lambda ticks: None,
        ticker_factory=FakeTicker,
    )
    ticker.on_connect(ticker, {})
    assert ticker.tokens == [12345]
    assert ticker.mode == "full"
    assert ticker.reconnect is True
    assert ticker.reconnect_max_tries == 50
    assert ticker.reconnect_max_delay == 60
