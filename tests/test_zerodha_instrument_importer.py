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
    assert instrument.company_name == "INFOSYS"
    assert instrument.tick_size == Decimal("0.05")


def test_non_tradable_nse_index_reference_row_is_skipped():
    row = nse_equity(
        instrument_token=256265,
        tradingsymbol="NIFTY 50",
        name="NIFTY 50",
        tick_size=0.0,
    )
    with pytest.raises(UnsupportedInstrumentRow, match="Non-tradable NSE index"):
        ZerodhaInstrumentImporter.parse_row(row)


def test_nse_snapshot_refresh_skips_zero_tick_index_reference_rows(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    report = ZerodhaInstrumentImporter.refresh_rows(
        [nse_equity(), nse_equity(
            instrument_token=256265,
            tradingsymbol="NIFTY 50",
            name="NIFTY 50",
            tick_size=0.0,
        )],
        store,
        exchange="NSE",
    )
    assert report.imported_count == 1
    assert report.skipped_count == 1
    assert store.find("INDIA:NSE:CASH:INFY").active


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



def test_nse_snapshot_refresh_inserts_updates_and_deactivates_scoped_rows(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    first = ZerodhaInstrumentImporter.refresh_rows(
        [nse_equity(), nse_equity(
            instrument_token=123, tradingsymbol="TCS", name="TCS"
        )],
        store,
        exchange="NSE",
    )
    assert first.inserted_count == 2
    assert first.updated_count == 0
    assert first.deactivated_count == 0

    second = ZerodhaInstrumentImporter.refresh_rows(
        [nse_equity(instrument_token=999, tick_size=0.1)],
        store,
        exchange="NSE",
    )

    assert second.inserted_count == 0
    assert second.updated_count == 1
    assert second.deactivated_count == 1
    infy = store.find("INDIA:NSE:CASH:INFY")
    assert infy.instrument_id == "WP:INDIA:NSE:CASH:INFY:SPOT"
    assert infy.provider_token == "999"
    assert infy.tick_size == Decimal("0.1")
    tcs = store.find("INDIA:NSE:CASH:TCS")
    assert tcs.active is False


def test_nse_snapshot_refresh_is_idempotent_and_audited(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    rows = [nse_equity()]
    first = ZerodhaInstrumentImporter.refresh_rows(rows, store, exchange="NSE")
    second = ZerodhaInstrumentImporter.refresh_rows(rows, store, exchange="NSE")

    assert first.inserted_count == 1
    assert second.unchanged_count == 1
    assert second.updated_count == 0
    runs = store.list_refresh_runs()
    assert len(runs) == 2
    assert runs[0]["exchange"] == "NSE"
    assert runs[0]["unchanged_count"] == 1


def test_refresh_rejects_empty_snapshot_without_deactivating_existing(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save(ZerodhaInstrumentImporter.parse_row(nse_equity()))

    with pytest.raises(ValueError, match="no supported instruments"):
        ZerodhaInstrumentImporter.refresh_rows([], store, exchange="NSE")

    assert store.find("INDIA:NSE:CASH:INFY").active is True
    assert store.list_refresh_runs() == ()


def test_refresh_aborts_on_unknown_row_inside_scope(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save(ZerodhaInstrumentImporter.parse_row(nse_equity()))

    with pytest.raises(ValueError, match="unsupported row exists"):
        ZerodhaInstrumentImporter.refresh_rows(
            [
                nse_equity(),
                nse_equity(tradingsymbol="UNKNOWN", instrument_type="XX"),
            ],
            store,
            exchange="NSE",
        )

    assert store.find("INDIA:NSE:CASH:INFY").active is True
    assert store.list_refresh_runs() == ()


def test_refresh_does_not_deactivate_other_exchange_or_segments(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    store.save_many([
        ZerodhaInstrumentImporter.parse_row(nse_equity()),
        ZerodhaInstrumentImporter.parse_row(nfo_option()),
    ])

    ZerodhaInstrumentImporter.refresh_rows(
        [nse_equity()], store, exchange="NSE"
    )

    assert store.find("INDIA:NFO:INDEX_OPTIONS:NIFTY26DEC25000CE:2026-12-29:25000:CALL").active
    assert store.find("INDIA:NSE:CASH:INFY").active


def test_refresh_rejects_unsupported_exchange(tmp_path):
    with pytest.raises(ValueError, match="not supported"):
        ZerodhaInstrumentImporter.refresh_rows(
            [nse_equity()], InstrumentStore(tmp_path / "instruments.db"),
            exchange="MCX",
        )


def test_fetch_and_refresh_uses_exchange_specific_kite_endpoint(tmp_path):
    class FakeKite:
        def __init__(self):
            self.requested_exchange = None

        def instruments(self, exchange=None):
            self.requested_exchange = exchange
            return [nse_equity()]

    client = FakeKite()
    store = InstrumentStore(tmp_path / "instruments.db")
    report = ZerodhaInstrumentImporter.fetch_and_refresh(
        client, store, exchange="NSE"
    )

    assert client.requested_exchange == "NSE"
    assert report.inserted_count == 1
    assert store.find("INDIA:NSE:CASH:INFY").active


def test_nfo_snapshot_refresh_reconciles_futures_and_options_together(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    future = nfo_option(
        instrument_type="FUT",
        segment="NFO-FUT",
        tradingsymbol="NIFTY26DECFUT",
        name="NIFTY",
        strike=0.0,
    )
    option_row = nfo_option()

    first = ZerodhaInstrumentImporter.refresh_rows(
        [future, option_row], store, exchange="NFO"
    )
    assert first.inserted_count == 2

    second = ZerodhaInstrumentImporter.refresh_rows(
        [future], store, exchange="NFO"
    )
    assert second.unchanged_count == 1
    assert second.deactivated_count == 1
    assert store.find("INDIA:NFO:INDEX_FUTURES:NIFTY26DECFUT:2026-12-29").active
    assert not store.find(
        "INDIA:NFO:INDEX_OPTIONS:NIFTY26DEC25000CE:2026-12-29:25000:CALL"
    ).active


def test_refresh_rejects_unsupported_row_in_nfo_refresh_scope(tmp_path):
    store = InstrumentStore(tmp_path / "instruments.db")
    future = nfo_option(
        instrument_type="FUT",
        segment="NFO-FUT",
        tradingsymbol="NIFTY26DECFUT",
        name="NIFTY",
        strike=0.0,
    )
    store.save(ZerodhaInstrumentImporter.parse_row(future))

    with pytest.raises(ValueError, match="unsupported row exists"):
        ZerodhaInstrumentImporter.refresh_rows(
            [
                future,
                nfo_option(
                    instrument_type="XX",
                    segment="NFO-OPT",
                    tradingsymbol="UNKNOWN",
                ),
            ],
            store,
            exchange="NFO",
        )

    assert store.find(
        "INDIA:NFO:INDEX_FUTURES:NIFTY26DECFUT:2026-12-29"
    ).active
    assert store.list_refresh_runs() == ()
