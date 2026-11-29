from datetime import date
from decimal import Decimal
import sqlite3

import pytest

from instruments import (
    AssetClass,
    Instrument,
    InstrumentStore,
    InstrumentType,
    Market,
    OptionType,
)


def equity(**overrides):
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
        "tick_size": Decimal("0.05"),
        "provider_symbol": "INFY",
        "provider_token": "408065",
    }
    values.update(overrides)
    return Instrument(**values)


def option():
    return Instrument(
        instrument_id="IN-NFO-OPT-NIFTY-2026-12-29-25000-CE",
        symbol="NIFTY",
        market="INDIA",
        exchange="NFO",
        segment="INDEX_OPTIONS",
        asset_class="INDEX",
        instrument_type="OPTION",
        currency="INR",
        timezone="Asia/Kolkata",
        tick_size="0.05",
        lot_size=65,
        expiry=date(2026, 12, 29),
        strike="25000",
        option_type=OptionType.CALL,
        underlying_symbol="NIFTY",
    )


def test_store_persists_and_reloads_equity(tmp_path):
    path = tmp_path / "instruments.db"
    original = equity()
    InstrumentStore(path).save(original)

    loaded = InstrumentStore(path).get(original.instrument_id)

    assert loaded == original
    assert loaded.tick_size == Decimal("0.05")
    assert loaded.provider_token == "408065"


def test_store_round_trips_derivative_metadata(tmp_path):
    original = option()
    store = InstrumentStore(tmp_path / "instruments.db")

    store.save(original)

    assert store.find(original.canonical_key) == original
    assert store.get(original.instrument_id).expiry == date(2026, 12, 29)


def test_duplicate_internal_id_is_rejected(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save(equity())

    with pytest.raises(sqlite3.IntegrityError):
        store.save(equity(symbol="TCS"))


def test_duplicate_contract_key_is_rejected(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save(equity())

    with pytest.raises(sqlite3.IntegrityError):
        store.save(equity(instrument_id="different-id"))


def test_batch_insert_rejects_duplicate_contracts_before_writing(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")

    with pytest.raises(ValueError, match="duplicate instrument contracts"):
        store.save_many([
            equity(),
            equity(instrument_id="second-id", symbol="TCS"),
            equity(instrument_id="third-id", symbol="INFY"),
        ])

    assert len(store) == 0


def test_batch_insert_rolls_back_on_existing_database_conflict(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save(equity())

    with pytest.raises(sqlite3.IntegrityError):
        store.save_many([
            equity(instrument_id="second-id", symbol="TCS"),
            equity(instrument_id="third-id"),
        ])

    # The first row in the batch must also be rolled back.
    assert len(store) == 1
    with pytest.raises(KeyError, match="Unknown instrument_id"):
        store.get("second-id")


def test_update_changes_provider_mapping_without_changing_internal_id(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save(equity())

    changed = equity(provider_symbol="INFY.NS", provider_token="new-token")
    store.update_instrument(changed)

    loaded = store.get(changed.instrument_id)
    assert loaded.provider_symbol == "INFY.NS"
    assert loaded.provider_token == "new-token"
    assert loaded.instrument_id == "IN-NSE-EQ-INFY"


def test_update_unknown_instrument_fails(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")

    with pytest.raises(KeyError, match="Unknown instrument_id"):
        store.update_instrument(equity())


def test_store_filters_market_and_active_instruments(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save_many([
        equity(),
        equity(
            instrument_id="US-NASDAQ-EQ-AAPL",
            symbol="AAPL",
            market="US",
            exchange="NASDAQ",
            currency="USD",
            timezone="America/New_York",
        ),
        equity(
            instrument_id="IN-NSE-EQ-TCS",
            symbol="TCS",
            active=False,
        ),
    ])

    assert [item.symbol for item in store.list_instruments(
        market="US", active_only=True
    )] == ["AAPL"]
    assert len(store.list_instruments(exchange="NSE")) == 2


def test_store_rejects_non_instrument_values(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")

    with pytest.raises(TypeError, match="Instrument"):
        store.save({"symbol": "INFY"})


def test_empty_batch_is_allowed(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save_many([])
    assert len(store) == 0


def test_store_search_and_paginate_instruments_in_sql(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save_many([
        equity(),
        equity(
            instrument_id="IN-NSE-EQ-TCS", symbol="TCS",
            provider_symbol="TCS", provider_token="123",
        ),
        equity(
            instrument_id="IN-NSE-EQ-RELIANCE", symbol="RELIANCE",
            provider_symbol="RELIANCE", provider_token="456",
        ),
    ])

    assert store.count_instruments(
        market="INDIA", exchange="NSE", active_only=True
    ) == 3
    assert store.count_instruments(search="rel", active_only=True) == 1
    page = store.list_instruments(
        market="INDIA", exchange="NSE", active_only=True,
        limit=1, offset=1,
    )
    assert len(page) == 1
    assert page[0].symbol == "RELIANCE"
    assert [item.symbol for item in store.list_instruments(
        search="inf", active_only=True
    )] == ["INFY"]


def test_store_round_trips_verified_company_name_and_searches_it(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    original = equity(company_name="Infosys Limited")
    store.save(original)

    loaded = store.get(original.instrument_id)
    assert loaded.company_name == "Infosys Limited"
    assert store.list_instruments(search="infosys", active_only=True)[0].symbol == "INFY"
    assert store.count_instruments(search="infosys", active_only=True) == 1


def test_existing_instrument_database_gets_additive_company_name_migration(tmp_path):
    path = tmp_path / "legacy-instruments.db"
    # Create the pre-company-name schema by initializing, then dropping the
    # additive field to simulate a database created by an older release.
    store = InstrumentStore(path)
    with sqlite3.connect(path) as con:
        con.execute("ALTER TABLE instruments DROP COLUMN company_name")
    migrated = InstrumentStore(path)
    columns = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(instruments)")}
    assert "company_name" in columns
    assert len(migrated) == 0
