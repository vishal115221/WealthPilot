from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from instruments.models import (
    AssetClass, Instrument, InstrumentType, Market, OptionType,
)
from scanner.fno_data_validation import validate_zerodha_fno_data


IST = ZoneInfo("Asia/Kolkata")


def _contract(kind, symbol, token, *, option=False):
    return Instrument(
        instrument_id=f"WP:{symbol}",
        symbol=symbol,
        market=Market.INDIA,
        exchange="NFO",
        segment="INDEX_OPTIONS" if option else "INDEX_FUTURES",
        asset_class=AssetClass.INDEX,
        instrument_type=kind,
        currency="INR",
        timezone="Asia/Kolkata",
        tick_size=Decimal("0.05"),
        lot_size=65,
        expiry=date(2026, 12, 29),
        strike=Decimal("25000") if option else None,
        option_type=OptionType.CALL if option else None,
        underlying_symbol="NIFTY",
        provider_symbol=symbol,
        provider_token=token,
    )


class FakeStore:
    def __init__(self, contracts):
        self.contracts = contracts

    def list_instruments(self, **kwargs):
        assert kwargs["market"] == Market.INDIA
        assert kwargs["exchange"] == "NFO"
        assert kwargs["active_only"] is True
        return self.contracts


class FakeKite:
    def __init__(self, contracts, *, bad_quote=False, short_history=False, zero_volume=False, missing_oi=False):
        self.contracts = contracts
        self.bad_quote = bad_quote
        self.short_history = short_history
        self.zero_volume = zero_volume
        self.missing_oi = missing_oi
        self.quote_calls = []
        self.history_calls = []

    def quote(self, symbols):
        self.quote_calls.append(symbols)
        result = {}
        for symbol in symbols:
            result[symbol] = {
                "last_price": 100.0,
                "volume": 0 if self.zero_volume else 10000,
                "oi": None if self.missing_oi else 50000,
                "depth": {
                    "buy": [{"price": 99.9}],
                    "sell": [{"price": 100.1}],
                },
            }
            if self.bad_quote:
                result[symbol]["depth"] = {"buy": [], "sell": []}
        return result

    def historical_data(self, **kwargs):
        self.history_calls.append(kwargs)
        count = 20 if self.short_history else 60
        start = datetime(2026, 11, 10, 9, 15, tzinfo=IST)
        rows = []
        for i in range(count):
            close = 100 + i
            rows.append({
                "date": start + timedelta(minutes=5 * i),
                "open": close - 0.2,
                "high": close + 0.5,
                "low": close - 0.5,
                "close": close,
                "volume": 1000,
                "oi": 50000,
            })
        return rows


def _fixtures():
    contracts = [
        _contract(InstrumentType.FUTURE, "NIFTY26DECFUT", "101"),
        _contract(InstrumentType.OPTION, "NIFTY26DEC25000CE", "202", option=True),
    ]
    return contracts, FakeStore(contracts)


def test_fno_diagnostics_passes_with_valid_quotes_and_history():
    contracts, store = _fixtures()
    kite = FakeKite(contracts)
    result = validate_zerodha_fno_data(
        kite, store, now=datetime(2026, 11, 22, 12, 0, tzinfo=IST)
    )

    assert result["status"] == "PASS"
    assert result["research_only"] is True
    assert result["read_only"] is True
    assert result["capability_readiness_changed"] is False
    assert result["summary"]["sampled_futures"] == 1
    assert result["summary"]["sampled_options"] == 1
    assert len(kite.quote_calls) == 1
    assert len(kite.history_calls) == 2
    assert all(call["oi"] is True for call in kite.history_calls)


def test_fno_diagnostics_fails_when_quote_depth_is_missing():
    contracts, store = _fixtures()
    kite = FakeKite(contracts, bad_quote=True)
    result = validate_zerodha_fno_data(
        kite, store, now=datetime(2026, 11, 22, 12, 0, tzinfo=IST)
    )

    assert result["status"] == "FAIL"
    assert any(
        check["status"] == "FAIL" and "quote:" in check["name"]
        for check in result["checks"]
    )


def test_fno_diagnostics_fails_when_history_is_below_scanner_minimum():
    contracts, store = _fixtures()
    kite = FakeKite(contracts, short_history=True)
    result = validate_zerodha_fno_data(
        kite, store, now=datetime(2026, 11, 22, 12, 0, tzinfo=IST)
    )

    assert result["status"] == "FAIL"
    assert any(
        check["status"] == "FAIL" and "historical:" in check["name"]
        for check in result["checks"]
    )


def test_fno_diagnostics_rejects_client_without_read_only_data_methods():
    _, store = _fixtures()

    try:
        validate_zerodha_fno_data(
            object(), store, now=datetime(2026, 11, 22, 12, 0, tzinfo=IST)
        )
    except TypeError as exc:
        assert "quote()" in str(exc)
    else:
        raise AssertionError("Expected TypeError for unsupported client.")



def test_expired_active_contracts_are_reported_but_not_metadata_failures():
    contracts, _ = _fixtures()
    expired = _contract(InstrumentType.FUTURE, "NIFTY26NOVFUT", "303")
    expired = Instrument(**{**expired.__dict__, "expiry": date(2026, 11, 20)})
    store = FakeStore([*contracts, expired])
    result = validate_zerodha_fno_data(
        FakeKite(contracts), store,
        now=datetime(2026, 11, 22, 12, 0, tzinfo=IST),
    )
    metadata = next(c for c in result["checks"] if c["name"] == "contract_metadata")
    assert metadata["status"] == "PASS"
    assert metadata["expired_active_count"] == 1
    assert result["summary"]["expired_active_contracts"] == 1


def test_index_contracts_are_prioritized_over_earlier_expiring_stock_contracts():
    contracts, _ = _fixtures()
    stock = Instrument(
        instrument_id="WP:360ONE26NOVFUT", symbol="360ONE26NOVFUT",
        market=Market.INDIA, exchange="NFO", segment="STOCK_FUTURES",
        asset_class=AssetClass.EQUITY, instrument_type=InstrumentType.FUTURE,
        currency="INR", timezone="Asia/Kolkata", tick_size=Decimal("0.05"),
        lot_size=100, expiry=date(2026, 11, 26), underlying_symbol="360ONE",
        provider_symbol="360ONE26NOVFUT", provider_token="404",
    )
    kite = FakeKite(contracts)
    validate_zerodha_fno_data(
        kite, FakeStore([stock, *contracts]),
        now=datetime(2026, 11, 22, 12, 0, tzinfo=IST),
    )
    assert kite.quote_calls[0] == [
        "NFO:NIFTY26DECFUT", "NFO:NIFTY26DEC25000CE"
    ]


def test_zero_volume_outside_session_is_warning_not_failure():
    contracts, store = _fixtures()
    result = validate_zerodha_fno_data(
        FakeKite(contracts, zero_volume=True), store,
        now=datetime(2026, 11, 22, 12, 0, tzinfo=IST),
    )
    quote_checks = [c for c in result["checks"] if "_quote:" in c["name"]]
    assert all(c["status"] == "WARN" for c in quote_checks)
    assert result["status"] == "WARN"


def test_zero_volume_during_regular_weekday_session_is_failure():
    contracts, store = _fixtures()
    result = validate_zerodha_fno_data(
        FakeKite(contracts, zero_volume=True), store,
        now=datetime(2026, 11, 23, 12, 0, tzinfo=IST),
    )
    quote_checks = [c for c in result["checks"] if "_quote:" in c["name"]]
    assert all(c["status"] == "FAIL" for c in quote_checks)


def test_missing_open_interest_remains_a_failure_even_outside_session():
    contracts, store = _fixtures()
    result = validate_zerodha_fno_data(
        FakeKite(contracts, missing_oi=True), store,
        now=datetime(2026, 11, 22, 12, 0, tzinfo=IST),
    )
    quote_checks = [c for c in result["checks"] if "_quote:" in c["name"]]
    assert all(c["status"] == "FAIL" for c in quote_checks)
