from datetime import date
import sqlite3

import pytest

from paper_trading.derivative_ledger import (
    get_derivative_account,
    get_derivative_positions,
    initialize_derivative_ledger,
    record_derivative_position,
)
from paper_trading.instrument_models import PaperInstrument
from paper_trading.ledger import get_account, initialize_ledger


def future():
    return PaperInstrument(
        "NIFTY26DEC", "NFO", "FUTURE", "FUTURES",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
    )


def call():
    return PaperInstrument(
        "NIFTY26DEC25000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="CALL",
    )


def test_derivative_account_requires_explicit_positive_allocation(tmp_path):
    db = tmp_path / "paper.db"
    with pytest.raises(ValueError):
        initialize_derivative_ledger(0, db)
    account = initialize_derivative_ledger(25000, db)
    assert account["initial_capital"] == 25000
    assert account["available_cash"] == 25000
    assert account["reserved_margin"] == 0


def test_reinitialization_never_resets_derivative_account(tmp_path):
    db = tmp_path / "paper.db"
    initialize_derivative_ledger(25000, db)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE paper_account SET available_cash_paise=1000000 WHERE id=1"
        )
    account = initialize_derivative_ledger(50000, db)
    assert account["initial_capital"] == 25000
    assert account["available_cash"] == 10000


def test_derivative_position_stores_contract_metadata_and_lot_units(tmp_path):
    db = tmp_path / "paper.db"
    initialize_derivative_ledger(25000, db)
    positions = record_derivative_position(
        future(), lots=2, average_price=25000, margin_reserved=50000,
        stop_price=24800, strategy_version="fut-v1", db_path=db,
    )
    row = positions[0]
    assert row["lots"] == 2
    assert row["quantity"] == 130
    assert row["lot_size"] == 65
    assert row["instrument_kind"] == "FUTURE"
    assert row["margin_reserved_paise"] == 5000000
    assert row["strategy_version"] == "fut-v1"


def test_same_underlying_different_option_rights_are_separate_positions(tmp_path):
    db = tmp_path / "paper.db"
    initialize_derivative_ledger(25000, db)
    record_derivative_position(call(), lots=1, average_price="120.00", db_path=db)
    put = PaperInstrument(
        "NIFTY26DEC25000PE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="PUT",
    )
    record_derivative_position(put, lots=1, average_price="115.00", db_path=db)
    assert len(get_derivative_positions(db)) == 2


def test_cash_instrument_cannot_be_written_to_derivative_ledger(tmp_path):
    db = tmp_path / "paper.db"
    initialize_derivative_ledger(25000, db)
    cash = PaperInstrument("INFY", "NSE", "CASH", "SWING")
    with pytest.raises(ValueError, match="NFO"):
        record_derivative_position(cash, lots=1, average_price=100, db_path=db)


def test_derivative_position_rejects_off_tick_price(tmp_path):
    db = tmp_path / "paper.db"
    initialize_derivative_ledger(25000, db)
    with pytest.raises(ValueError, match="tick_size"):
        record_derivative_position(call(), lots=1, average_price="120.03", db_path=db)


def test_derivative_ledger_uses_existing_shared_cash_account(tmp_path):
    db = tmp_path / "paper.db"
    initialize_ledger(50000, db)
    with pytest.raises(ValueError, match="shared Paper capital"):
        initialize_derivative_ledger(25000, db)
    initialize_derivative_ledger(None, db)
    assert get_account(db)["available_cash"] == 50000
    assert get_derivative_account(db)["available_cash"] == 50000
    with sqlite3.connect(db) as connection:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
    assert "paper_derivative_account" not in tables


def test_lot_count_must_be_positive_integer(tmp_path):
    db = tmp_path / "paper.db"
    initialize_derivative_ledger(25000, db)
    with pytest.raises(ValueError, match="positive integer"):
        record_derivative_position(future(), lots=1.25, average_price=25000, db_path=db)


def test_snapshot_cannot_change_existing_holding_style(tmp_path):
    db = tmp_path / "paper.db"
    initialize_derivative_ledger(25000, db)
    record_derivative_position(future(), lots=1, average_price=25000, db_path=db)

    intraday_future = PaperInstrument(
        "NIFTY26DEC", "NFO", "FUTURE", "FUTURES",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        holding_style="INTRADAY",
    )
    with pytest.raises(ValueError, match="holding style"):
        record_derivative_position(
            intraday_future, lots=2, average_price=25100, db_path=db
        )

    position = get_derivative_positions(db)[0]
    assert position["holding_style"] == "SWING"
    assert position["lots"] == 1


def test_snapshot_cannot_overwrite_execution_managed_position(tmp_path):
    db = tmp_path / "paper.db"
    initialize_derivative_ledger(25000, db)
    record_derivative_position(future(), lots=1, average_price=25000, db_path=db)
    with sqlite3.connect(db) as connection:
        connection.execute("""
            UPDATE paper_derivative_positions
            SET execution_managed=1
            WHERE contract_key=?
        """, (future().contract_key,))

    with pytest.raises(ValueError, match="Execution-managed"):
        record_derivative_position(
            future(), lots=2, average_price=25100, db_path=db
        )

    position = get_derivative_positions(db)[0]
    assert position["lots"] == 1
    assert position["average_price_paise"] == 2500000
    assert position["execution_managed"] == 1
