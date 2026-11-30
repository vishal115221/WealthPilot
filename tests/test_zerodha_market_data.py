from datetime import datetime, timezone

import pandas as pd
import pytest

from data.providers.zerodha_provider import (
    ZerodhaMarketDataProvider,
    _exchange_symbol,
)
from brokers.zerodha.market_stream import create_market_stream
from config.capabilities import set_capability_enabled, CapabilityDisabledError


class FakeKite:
    def __init__(self):
        self.historical_args = None
        self.historical_calls = []
        self.instrument_calls = 0

    def instruments(self, exchange=None):
        self.instrument_calls += 1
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
        self.historical_calls.append(kwargs)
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


def test_historical_candles_accept_pre_resolved_instrument_token():
    kite = FakeKite()
    result = ZerodhaMarketDataProvider(kite).get_historical_candles(
        "RELIANCE",
        from_date=datetime(2026, 11, 16, tzinfo=timezone.utc),
        to_date=datetime(2026, 11, 16, 12, tzinfo=timezone.utc),
        interval="5m",
        instrument_token=98765,
    )
    assert len(result) == 1
    assert kite.instrument_calls == 0
    assert kite.historical_args["instrument_token"] == 98765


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



def test_zerodha_provider_supports_period_and_chunks_daily_history():
    kite = FakeKite()
    provider = ZerodhaMarketDataProvider(kite)
    result = provider.get_historical_candles(
        "RELIANCE",
        period="5y",
        interval="1d",
    )
    assert not result.empty
    assert len(kite.historical_calls) == 2
    assert all(call["interval"] == "day" for call in kite.historical_calls)
    assert kite.historical_calls[0]["from_date"].tzinfo is not None
    assert str(kite.historical_calls[0]["from_date"].tzinfo) == "Asia/Kolkata"


def test_zerodha_provider_caches_instrument_master():
    kite = FakeKite()
    provider = ZerodhaMarketDataProvider(kite)
    assert provider.resolve_instrument_token("RELIANCE") == 12345
    assert provider.resolve_instrument_token("RELIANCE.NS") == 12345
    assert kite.instrument_calls == 1



@pytest.mark.parametrize("capability_id", ["market.india", "exchange.nse", "segment.nse_cash"])
def test_direct_zerodha_history_respects_disabled_market_capabilities(
    tmp_path, capability_id
):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled(capability_id, False, db_path=capability_db)
    kite = FakeKite()

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        ZerodhaMarketDataProvider(kite).get_historical_candles(
            "RELIANCE",
            period="5d",
            interval="1d",
            capability_db_path=capability_db,
        )

    assert kite.instrument_calls == 0
    assert kite.historical_calls == []


def test_direct_nfo_history_requires_explicit_unready_segment(tmp_path):
    kite = FakeKite()
    with pytest.raises(ValueError, match="explicit futures or options segment"):
        ZerodhaMarketDataProvider(kite).get_historical_candles(
            "NIFTY26NOVFUT",
            period="5d",
            interval="1d",
            exchange="NFO",
            capability_db_path=tmp_path / "capabilities.db",
        )

    assert kite.instrument_calls == 0
    assert kite.historical_calls == []



@pytest.mark.parametrize("method_name", ["get_quote", "get_ltp"])
def test_direct_zerodha_quote_methods_respect_disabled_market(
    tmp_path, method_name
):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("market.india", False, db_path=capability_db)
    kite = FakeKite()
    provider = ZerodhaMarketDataProvider(kite)

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        getattr(provider, method_name)(
            ["RELIANCE"], capability_db_path=capability_db
        )

    assert kite.instrument_calls == 0



def test_qualified_nfo_symbol_cannot_bypass_segment_capability(tmp_path):
    kite = FakeKite()
    provider = ZerodhaMarketDataProvider(kite)

    with pytest.raises(ValueError, match="explicit futures or options segment"):
        provider.get_historical_candles(
            "NFO:NIFTY26NOVFUT",
            period="5d",
            interval="1d",
            capability_db_path=tmp_path / "capabilities.db",
        )

    assert kite.instrument_calls == 0
    assert kite.historical_calls == []



def test_direct_instrument_resolution_respects_disabled_cash_segment(tmp_path):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("segment.nse_cash", False, db_path=capability_db)
    kite = FakeKite()

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        ZerodhaMarketDataProvider(kite).resolve_instrument_token(
            "RELIANCE", capability_db_path=capability_db
        )

    assert kite.instrument_calls == 0


def test_historical_retry_recovers_after_transient_rate_limit(monkeypatch):
    class RateLimitError(Exception):
        status_code = 429

    class FlakyKite(FakeKite):
        def __init__(self):
            super().__init__()
            self.attempts = 0

        def historical_data(self, **kwargs):
            self.attempts += 1
            if self.attempts < 3:
                raise RateLimitError("rate limit")
            return [{"date": datetime(2026, 11, 16, 9, 15, tzinfo=timezone.utc),
                     "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000}]

    delays = []
    monkeypatch.setattr("data.providers.zerodha_provider.time.sleep", delays.append)
    kite = FlakyKite()
    provider = ZerodhaMarketDataProvider(
        kite, historical_min_interval=0, retry_base_delay=0.25,
        historical_max_retries=2,
    )
    result = provider.get_historical_candles("RELIANCE", period="5d", interval="1d")

    assert not result.empty
    assert kite.attempts == 3
    assert delays == [0.25, 0.5]


def test_historical_retry_stops_after_configured_attempts(monkeypatch):
    class TemporaryServerError(Exception):
        status_code = 503

    class AlwaysFailKite(FakeKite):
        def __init__(self):
            super().__init__()
            self.attempts = 0

        def historical_data(self, **kwargs):
            self.attempts += 1
            raise TemporaryServerError("service unavailable")

    monkeypatch.setattr("data.providers.zerodha_provider.time.sleep", lambda _: None)
    kite = AlwaysFailKite()
    provider = ZerodhaMarketDataProvider(
        kite, historical_min_interval=0, retry_base_delay=0,
        historical_max_retries=2,
    )

    with pytest.raises(TemporaryServerError):
        provider.get_historical_candles("RELIANCE", period="5d", interval="1d")

    assert kite.attempts == 3


def test_historical_retry_does_not_retry_non_transient_errors(monkeypatch):
    class BadRequestError(Exception):
        status_code = 400

    class InvalidRequestKite(FakeKite):
        def __init__(self):
            super().__init__()
            self.attempts = 0

        def historical_data(self, **kwargs):
            self.attempts += 1
            raise BadRequestError("invalid instrument token")

    monkeypatch.setattr("data.providers.zerodha_provider.time.sleep", lambda _: None)
    kite = InvalidRequestKite()
    provider = ZerodhaMarketDataProvider(
        kite, historical_min_interval=0, retry_base_delay=0,
        historical_max_retries=3,
    )

    with pytest.raises(BadRequestError):
        provider.get_historical_candles("RELIANCE", period="5d", interval="1d")

    assert kite.attempts == 1


def test_historical_retry_rejects_negative_configuration():
    with pytest.raises(ValueError, match="cannot be negative"):
        ZerodhaMarketDataProvider(FakeKite(), historical_max_retries=-1)

def test_batched_quotes_cover_universe_in_chunks_and_report_completeness():
    class BatchKite(FakeKite):
        def __init__(self):
            super().__init__()
            self.quote_batches = []

        def quote(self, instruments):
            self.quote_batches.append(list(instruments))
            return {item: {"last_price": 100.0} for item in instruments}

    kite = BatchKite()
    result = ZerodhaMarketDataProvider(kite).get_quotes_batched(
        [f"S{i}" for i in range(1001)], batch_size=500,
    )
    assert result["complete"] is True
    assert result["requested_count"] == 1001
    assert result["quoted_count"] == 1001
    assert result["batch_count"] == 3
    assert [len(batch) for batch in kite.quote_batches] == [500, 500, 1]



def test_batched_quotes_validate_capability_once_per_exchange(monkeypatch):
    import data.providers.zerodha_provider as provider_module

    checks = []
    monkeypatch.setattr(
        provider_module,
        "_require_exchange_capability",
        lambda exchange, **kwargs: checks.append(exchange),
    )

    class BatchKite(FakeKite):
        def quote(self, instruments):
            return {item: {"last_price": 100.0} for item in instruments}

    result = ZerodhaMarketDataProvider(BatchKite()).get_quotes_batched(
        [f"S{i}" for i in range(1001)], batch_size=500,
    )

    assert result["complete"] is True
    assert checks == ["NSE"]


def test_batched_quotes_report_partial_batch_failures_without_claiming_complete():
    class PartialKite(FakeKite):
        def __init__(self):
            super().__init__()
            self.calls = 0

        def quote(self, instruments):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary quote failure")
            return {item: {"last_price": 100.0} for item in instruments}

    result = ZerodhaMarketDataProvider(PartialKite()).get_quotes_batched(
        [f"S{i}" for i in range(501)], batch_size=500,
    )
    assert result["complete"] is False
    assert result["quoted_count"] == 1
    assert len(result["batch_errors"]) == 1
    assert len(result["batch_errors"][0]["symbols"]) == 500


def test_batched_quotes_deduplicate_symbols_and_validate_batch_size():
    provider = ZerodhaMarketDataProvider(FakeKite())
    result = provider.get_quotes_batched(["RELIANCE", "RELIANCE", "TCS"])
    assert result["requested_count"] == 2
    with pytest.raises(ValueError, match="between 1 and 500"):
        provider.get_quotes_batched(["RELIANCE"], batch_size=501)

