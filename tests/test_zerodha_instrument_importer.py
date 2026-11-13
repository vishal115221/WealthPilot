from datetime import date
from decimal import Decimal

import pytest

from instruments import InstrumentStore, InstrumentType, OptionType
from instruments.importers import (
    UnsupportedInstrumentRow,
    ZerodhaInstrumentImporter,
)


def nse_equity(**overrides):
    row = {
        "instrument_token": 408065,
        "exchange_token": "1594",
        "tradingsymbol": "INFY",
        "name": "INFOSYS",
        "last_price": 1500.0,
        "expiry": None,
        "strike": 0.0,
        "tick_size": 0.05,
        "lot_size": 1,
        "instrument_type": "EQ",
        "segment": "NSE",
        "exchange": "NSE",
    }
    row.update(overrides)
    return row


def nfo_option(**overrides):
    row = {
        "instrument_token": 123456,
        "exchange_token": "123456",
        "tradingsymbol": "NIFTY26DEC25000CE",
        "name": "NIFTY",
        "last_price": 120.0,
        "expiry": date(2026, 12, 29),
        "strike": 25000.0,
        "tick_size": 0.05,
        "lot_size": 65,
        "instrument_type": "CE",
        "segment": "NFO-OPT",
        "exchange": "NFO",
    }
    row.update(overrides)
    return row


def test_parse_nse_equity_row():
    instrument = ZerodhaInstrumentImporter.parse_row(nse_equity())

    assert instrument.symbol == "INFY"
    assert instrument.exchange == "NSE"
    assert instrument.segment == "CASH"
    assert instrument.instrument_type is InstrumentType.SPOT
    assert instrument.provider_token == "408065"
    assert instrument.tick_size == Decimal("0.05")


def test_parse_nfo_option_row():
    instrument = ZerodhaInstrumentImporter.parse_row(nfo_option())

    assert instrument.exchange == "NFO"
    assert instrument.segment == "INDEX_OPTIONS"
    assert instrument.instrument_type is InstrumentType.OPTION
    assert instrument.option_type is OptionType.CALL
    assert instrument.strike == Decimal("25000")
    assert instrument.expiry == date(2026, 12, 29)
    assert instrument.underlying_symbol == "NIFTY"


@pytest.mark.parametrize(
    "source_type,segment,asset_class",
    [
        ("FUT", "STOCK_FUTURES", "EQUITY"),
        ("PE", "STOCK_OPTIONS", "EQUITY"),
    ],
)
def test_parse_other_supported_nfo_contracts(source_type, segment, asset_class):
    row = nfo_option(
        instrument_type="FUT" if source_type == "FUT" else source_type,
        segment="NFO-FUT" if source_type == "FUT" else "NFO-OPT",
        tradingsymbol=(
            "SBIN26DECFUT" if source_type == "FUT"
            else "SBIN26DEC1000PE"
        ),
        name="SBIN",
        strike=1000.0 if source_type == "PE" else 0.0,
    )
    instrument = ZerodhaInstrumentImporter.parse_row(row)

    assert instrument.segment == segment
    assert instrument.asset_class.value == asset_class
    assert instrument.instrument_type.value == (
        "OPTION" if source_type in {"CE", "PE"} else "FUTURE"
    )


def test_unsupported_exchange_or_product_is_explicitly_skipped():
    with pytest.raises(UnsupportedInstrumentRow, match="MCX/MCX/FUT"):
        ZerodhaInstrumentImporter.parse_row(
            nse_equity(exchange="MCX", segment="MCX", instrument_type="FUT")
        )


def test_import_rows_persists_supported_and_reports_skipped(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    report = ZerodhaInstrumentImporter.import_rows(
        [
            nse_equity(),
            nfo_option(),
            nse_equity(exchange="MCX", instrument_type="FUTCOM"),
        ],
        store,
    )

    assert report.received_count == 3
    assert report.imported_count == 2
    assert report.skipped_count == 1
    assert len(store) == 2
    assert report.source == "ZERODHA_KITE"


def test_malformed_supported_row_aborts_before_any_storage(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")

    with pytest.raises(ValueError, match="tick_size"):
        ZerodhaInstrumentImporter.import_rows(
            [nse_equity(), nse_equity(tradingsymbol="BAD", tick_size=0)],
            store,
        )

    assert len(store) == 0


def test_import_rejects_duplicate_contracts_atomically(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")

    with pytest.raises(ValueError, match="duplicate instrument"):
        ZerodhaInstrumentImporter.import_rows(
            [nse_equity(), nse_equity()],
            store,
        )

    assert len(store) == 0


def test_fetch_and_import_uses_client_instrument_endpoint(tmp_path):
    class FakeKite:
        def __init__(self):
            self.exchange = None

        def instruments(self, exchange=None):
            self.exchange = exchange
            return [nse_equity()]

    client = FakeKite()
    store = InstrumentStore(tmp_path / "instruments.db")

    report = ZerodhaInstrumentImporter.fetch_and_import(
        client, store, exchange="NSE"
    )

    assert client.exchange == "NSE"
    assert report.imported_count == 1
    assert store.get("WP:INDIA:NSE:CASH:INFY:SPOT") is not None


def test_fetch_and_import_requires_instruments_method(tmp_path):
    with pytest.raises(TypeError, match="instruments"):
        ZerodhaInstrumentImporter.fetch_and_import(
            object(), InstrumentStore(tmp_path / "instruments.db")
        )



def test_parse_index_put_uses_kite_pe_type():
    instrument = ZerodhaInstrumentImporter.parse_row(
        nfo_option(
            instrument_type="PE",
            tradingsymbol="NIFTY26DEC25000PE",
            name="NIFTY",
        )
    )

    assert instrument.asset_class.value == "INDEX"
    assert instrument.segment == "INDEX_OPTIONS"
    assert instrument.option_type is OptionType.PUT


def test_parse_stock_future_uses_nfo_fut_segment():
    instrument = ZerodhaInstrumentImporter.parse_row(
        nfo_option(
            instrument_type="FUT",
            segment="NFO-FUT",
            tradingsymbol="SBIN26DECFUT",
            name="SBIN",
            strike=0.0,
        )
    )

    assert instrument.asset_class.value == "EQUITY"
    assert instrument.segment == "STOCK_FUTURES"
    assert instrument.instrument_type is InstrumentType.FUTURE


def test_nfo_option_requires_kite_option_segment():
    with pytest.raises(UnsupportedInstrumentRow, match="NFO/NFO-FUT/CE"):
        ZerodhaInstrumentImporter.parse_row(
            nfo_option(segment="NFO-FUT", instrument_type="CE")
        )
