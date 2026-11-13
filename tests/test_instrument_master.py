from datetime import date
from decimal import Decimal

import pytest

from instruments import (
    AssetClass,
    Instrument,
    InstrumentRegistry,
    InstrumentType,
    Market,
    OptionType,
)


def make_equity(**overrides):
    values = {
        "instrument_id": "IN-NSE-EQ-INFY",
        "symbol": "INFY",
        "market": Market.INDIA,
        "exchange": "NSE",
        "segment": "CASH",
        "asset_class": AssetClass.EQUITY,
        "instrument_type": InstrumentType.SPOT,
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "tick_size": "0.05",
    }
    values.update(overrides)
    return Instrument(**values)


def make_option(**overrides):
    values = {
        "instrument_id": "IN-NFO-OPT-NIFTY-2026-12-29-25000-CE",
        "symbol": "NIFTY",
        "market": "INDIA",
        "exchange": "NFO",
        "segment": "INDEX_OPTIONS",
        "asset_class": "INDEX",
        "instrument_type": "OPTION",
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "tick_size": "0.05",
        "lot_size": 65,
        "contract_multiplier": "1",
        "expiry": date(2026, 12, 29),
        "strike": "25000",
        "option_type": "CALL",
        "underlying_symbol": "NIFTY",
    }
    values.update(overrides)
    return Instrument(**values)


def test_equity_instrument_normalizes_metadata_and_decimal_values():
    instrument = make_equity(
        market="india",
        exchange=" NSE ",
        segment=" cash ",
        tick_size="0.05",
    )

    assert instrument.market is Market.INDIA
    assert instrument.exchange == "NSE"
    assert instrument.segment == "cash"
    assert instrument.tick_size == Decimal("0.05")
    assert instrument.canonical_key == "INDIA:NSE:CASH:INFY"


def test_option_instrument_has_contract_identity():
    instrument = make_option()

    assert instrument.instrument_type is InstrumentType.OPTION
    assert instrument.option_type is OptionType.CALL
    assert instrument.strike == Decimal("25000")
    assert instrument.canonical_key == (
        "INDIA:NFO:INDEX_OPTIONS:NIFTY:2026-12-29:25000:CALL"
    )


def test_future_requires_expiry_and_underlying():
    with pytest.raises(ValueError, match="expiry date"):
        make_equity(
            instrument_type="FUTURE",
            expiry=None,
            underlying_symbol="INFY",
        )


def test_option_requires_strike_and_option_type():
    with pytest.raises(ValueError, match="strike and option_type"):
        make_option(option_type=None)


def test_non_option_cannot_have_strike_or_option_type():
    with pytest.raises(ValueError, match="only valid for options"):
        make_equity(strike="100")


@pytest.mark.parametrize("tick_size", ["0", "-0.05", "NaN", "Infinity"])
def test_tick_size_must_be_finite_and_positive(tick_size):
    with pytest.raises(ValueError, match="tick_size"):
        make_equity(tick_size=tick_size)


@pytest.mark.parametrize("lot_size", [0, -1, 1.5, True])
def test_lot_size_must_be_positive_integer(lot_size):
    with pytest.raises(ValueError, match="lot_size"):
        make_equity(lot_size=lot_size)


def test_registry_rejects_duplicate_internal_id():
    registry = InstrumentRegistry([make_equity()])

    with pytest.raises(ValueError, match="Duplicate instrument_id"):
        registry.register(make_equity(symbol="TCS"))


def test_registry_rejects_duplicate_contract_key():
    registry = InstrumentRegistry([make_equity()])

    with pytest.raises(ValueError, match="Duplicate instrument contract"):
        registry.register(
            make_equity(instrument_id="another-id")
        )


def test_registry_looks_up_instrument_by_id_and_contract_key():
    instrument = make_equity()
    registry = InstrumentRegistry([instrument])

    assert registry.get(instrument.instrument_id) == instrument
    assert registry.find(instrument.canonical_key) == instrument


def test_registry_filters_by_market_exchange_and_asset_type():
    instruments = [
        make_equity(),
        make_equity(
            instrument_id="US-NASDAQ-EQ-AAPL",
            symbol="AAPL",
            market="US",
            exchange="NASDAQ",
            currency="USD",
            timezone="America/New_York",
        ),
        make_option(),
    ]
    registry = InstrumentRegistry(instruments)

    assert [item.symbol for item in registry.list_instruments(
        market="US"
    )] == ["AAPL"]
    assert [item.symbol for item in registry.list_instruments(
        exchange="NFO",
        instrument_type="OPTION",
    )] == ["NIFTY"]


def test_registry_can_exclude_inactive_instruments():
    registry = InstrumentRegistry([
        make_equity(),
        make_equity(
            instrument_id="IN-NSE-EQ-TCS",
            symbol="TCS",
            active=False,
        ),
    ])

    assert len(registry.list_instruments(active_only=True)) == 1
    assert len(registry.list_instruments()) == 2


def test_registry_rejects_non_instrument_values():
    registry = InstrumentRegistry()

    with pytest.raises(TypeError, match="Instrument"):
        registry.register({"symbol": "INFY"})
