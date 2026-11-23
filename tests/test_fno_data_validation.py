from dataclasses import replace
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
    def __init__(self, contracts, *, bad_quote=False, short_history=False, zero_volume=False, missing_oi=False, empty_history_tokens=None, last_price=25000.0):
        self.contracts = contracts
        self.last_price = last_price
        self.bad_quote = bad_quote
        self.short_history = short_history
        self.zero_volume = zero_volume
        self.missing_oi = missing_oi
        self.empty_history_tokens = {int(token) for token in (empty_history_tokens or [])}
        self.quote_calls = []
        self.history_calls = []

    def quote(self, symbols):
        self.quote_calls.append(symbols)
        result = {}
        for symbol in symbols:
            result[symbol] = {
                "last_price": self.last_price,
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
        if int(kwargs['instrument_token']) in self.empty_history_tokens:
            return []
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
        replace(
            _contract(InstrumentType.OPTION, "NIFTY26DEC25000PE", "203", option=True),
            option_type=OptionType.PUT,
        ),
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
    assert result["summary"]["sampled_options"] == 2
    assert len(kite.quote_calls) == 2
    assert kite.quote_calls[0] == ["NFO:NIFTY26DECFUT"]
    assert set(kite.quote_calls[1]) == {"NFO:NIFTY26DEC25000CE", "NFO:NIFTY26DEC25000PE"}
    assert len(kite.history_calls) == 3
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
    assert kite.quote_calls[0] == ["NFO:NIFTY26DECFUT"]
    assert set(kite.quote_calls[1]) == {"NFO:NIFTY26DEC25000CE", "NFO:NIFTY26DEC25000PE"}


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



def test_option_sampling_covers_both_sides_near_chain_midpoint():
    _, store = _fixtures()
    base = _contract(
        InstrumentType.OPTION, "NIFTY26DEC25000PE", "303", option=True
    )
    options = [
        replace(base, instrument_id="WP:24000CE", symbol="NIFTY26DEC24000CE",
                provider_symbol="NIFTY26DEC24000CE", provider_token="304",
                strike=Decimal("24000"), option_type=OptionType.CALL),
        replace(base, instrument_id="WP:25000CE", symbol="NIFTY26DEC25000CE",
                provider_symbol="NIFTY26DEC25000CE", provider_token="305",
                strike=Decimal("25000"), option_type=OptionType.CALL),
        replace(base, instrument_id="WP:25000PE", symbol="NIFTY26DEC25000PE",
                provider_symbol="NIFTY26DEC25000PE", provider_token="303",
                strike=Decimal("25000"), option_type=OptionType.PUT),
        replace(base, instrument_id="WP:26000PE", symbol="NIFTY26DEC26000PE",
                provider_symbol="NIFTY26DEC26000PE", provider_token="306",
                strike=Decimal("26000"), option_type=OptionType.PUT),
    ]
    kite = FakeKite([], last_price=25000.0)
    result = validate_zerodha_fno_data(
        kite, FakeStore([store.contracts[0], *options]),
        now=datetime(2026, 11, 22, 12, 0, tzinfo=IST),
        max_option_samples=3,
    )
    selected = kite.quote_calls[1]
    assert len(selected) == 2
    assert "NFO:NIFTY26DEC25000CE" in selected
    assert "NFO:NIFTY26DEC25000PE" in selected
    assert result["summary"]["sampled_options"] == 2



def test_option_samples_are_selected_near_live_future_price():
    from scanner.fno_data_validation import _select_option_samples

    base = _contract(
        InstrumentType.OPTION, "BANKNIFTY26DEC63500CE", "501", option=True
    )
    chain = [
        replace(base, symbol="BANKNIFTY26DEC57500CE",
                provider_symbol="BANKNIFTY26DEC57500CE", strike=Decimal("57500"),
                underlying_symbol="BANKNIFTY"),
        replace(base, symbol="BANKNIFTY26DEC63500CE",
                provider_symbol="BANKNIFTY26DEC63500CE", strike=Decimal("63500"),
                underlying_symbol="BANKNIFTY"),
        replace(base, symbol="BANKNIFTY26DEC63600PE",
                provider_symbol="BANKNIFTY26DEC63600PE", strike=Decimal("63600"),
                option_type=OptionType.PUT, underlying_symbol="BANKNIFTY"),
        replace(base, symbol="BANKNIFTY26DEC64500PE",
                provider_symbol="BANKNIFTY26DEC64500PE", strike=Decimal("64500"),
                option_type=OptionType.PUT, underlying_symbol="BANKNIFTY"),
    ]
    selected = _select_option_samples(
        chain, date(2026, 11, 23), 2,
        underlying_price=63549.4, underlying_symbol="BANKNIFTY",
    )
    assert {float(item.strike) for item in selected} == {63500.0, 63600.0}
    assert {item.option_type for item in selected} == {OptionType.CALL, OptionType.PUT}



def test_option_selector_rejects_distant_strikes_instead_of_falling_back():
    from scanner.fno_data_validation import _select_option_samples

    base = _contract(InstrumentType.OPTION, "BANKNIFTY26DEC57700CE", "601", option=True)
    chain = [
        replace(base, symbol="BANKNIFTY26DEC57700CE", provider_symbol="BANKNIFTY26DEC57700CE", underlying_symbol="BANKNIFTY", strike=Decimal("57700")),
        replace(base, symbol="BANKNIFTY26DEC57700PE", provider_symbol="BANKNIFTY26DEC57700PE", underlying_symbol="BANKNIFTY", strike=Decimal("57700"), option_type=OptionType.PUT),
    ]
    assert _select_option_samples(chain, date(2026, 11, 23), 3, underlying_price=63549.4, underlying_symbol="BANKNIFTY") == []

def test_option_sampling_is_skipped_without_valid_future_ltp():
    contracts, store = _fixtures()
    kite = FakeKite(contracts, last_price=0)
    result = validate_zerodha_fno_data(
        kite, store, now=datetime(2026, 11, 23, 12, 0, tzinfo=IST),
    )
    assert result["summary"]["sampled_options"] == 0
    endpoint = next(c for c in result["checks"] if c["name"] == "quote_endpoint")
    assert endpoint["status"] == "FAIL"
    assert "no valid LTP" in endpoint["message"]


def test_spread_is_calculated_using_bid_ask_midpoint():
    from scanner.fno_data_validation import _quote_check

    status, message, metrics = _quote_check({
        "last_price": 50.0,
        "volume": 1000,
        "oi": 10000,
        "depth": {
            "buy": [{"price": 99.0}],
            "sell": [{"price": 101.0}],
        },
    }, market_open=True)
    assert status == "PASS"
    assert metrics["midpoint"] == 100.0
    assert metrics["spread_pct"] == 2.0
    assert metrics["ltp_within_bid_ask"] is False


def test_empty_option_history_reports_token_range_and_response_shape():
    contracts, store = _fixtures()
    option_token = next(
        item.provider_token for item in contracts
        if item.instrument_type == InstrumentType.OPTION
    )
    result = validate_zerodha_fno_data(
        FakeKite(contracts, empty_history_tokens={option_token}), store,
        now=datetime(2026, 11, 22, 12, 0, tzinfo=IST),
    )
    history = next(
        c for c in result["checks"] if c["name"].startswith("option_historical:")
    )
    assert history["status"] == "FAIL"
    assert history["returned_rows"] == 0
    assert history["response_type"] == "list"
    assert history["instrument_token"] == option_token
    assert history["interval"] == "5minute"


def test_quote_failure_includes_raw_zerodha_fields_and_depth_counts():
    contracts, store = _fixtures()
    result = validate_zerodha_fno_data(
        FakeKite(contracts, missing_oi=True), store,
        now=datetime(2026, 11, 22, 12, 0, tzinfo=IST),
    )
    quote = next(c for c in result["checks"] if "_quote:" in c["name"])
    assert quote["status"] == "FAIL"
    assert quote["raw_open_interest"] is None
    assert quote["raw_volume"] == 10000
    assert quote["buy_depth_levels"] == 1
