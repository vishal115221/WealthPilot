from datetime import date
from decimal import Decimal

import pytest

from paper_trading.instrument_models import PaperInstrument


def test_cash_instrument_normalizes_identity_and_uses_one_share_per_unit():
    instrument = PaperInstrument(" infy ", "nse", "cash", "swing")
    assert instrument.contract_key == "NSE:INFY"
    assert instrument.validate_lot_quantity(3) == 3
    assert instrument.validate_price("100.05") == Decimal("100.05")


def test_futures_contract_key_includes_expiry_and_lot_size():
    instrument = PaperInstrument(
        "NIFTY26DEC", "NFO", "FUTURE", "FUTURES",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
    )
    assert instrument.contract_key == "NFO:NIFTY26DEC:2026-12-31"
    assert instrument.validate_lot_quantity(2) == 130


def test_option_contract_key_distinguishes_strike_and_right():
    call = PaperInstrument(
        "NIFTY26DEC25000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="CALL",
    )
    put = PaperInstrument(
        "NIFTY26DEC25000PE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="PUT",
    )
    assert call.contract_key != put.contract_key


@pytest.mark.parametrize("kwargs", [
    {"symbol": "", "exchange": "NSE", "kind": "CASH", "strategy": "SWING"},
    {"symbol": "INFY", "exchange": "NFO", "kind": "CASH", "strategy": "SWING"},
    {"symbol": "INFY", "exchange": "NSE", "kind": "CASH", "strategy": "FUTURES"},
    {"symbol": "NIFTY", "exchange": "NFO", "kind": "FUTURE", "strategy": "FUTURES",
     "lot_size": 1, "underlying": "NIFTY", "expiry": date(2026, 12, 31)},
    {"symbol": "NIFTYCE", "exchange": "NFO", "kind": "OPTION", "strategy": "OPTIONS",
     "lot_size": 65, "underlying": "NIFTY", "expiry": date(2026, 12, 31),
     "strike": 25000},
    {"symbol": "NIFTYFUT", "exchange": "NFO", "kind": "FUTURE", "strategy": "OPTIONS",
     "lot_size": 65, "underlying": "NIFTY", "expiry": date(2026, 12, 31)},
])
def test_invalid_instrument_metadata_is_rejected(kwargs):
    with pytest.raises(ValueError):
        PaperInstrument(**kwargs)


def test_derivative_requires_nfo_exchange():
    with pytest.raises(ValueError, match="exchange NFO"):
        PaperInstrument(
            "NIFTYFUT", "NSE", "FUTURE", "FUTURES",
            lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        )


def test_fractional_lots_are_rejected():
    instrument = PaperInstrument(
        "NIFTYFUT", "NFO", "FUTURE", "FUTURES",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
    )
    with pytest.raises(ValueError, match="positive integer"):
        instrument.validate_lot_quantity(1.5)


def test_off_tick_price_is_rejected():
    instrument = PaperInstrument("INFY", "NSE", "CASH", "INTRADAY")
    with pytest.raises(ValueError, match="tick_size"):
        instrument.validate_price("100.03")


def test_non_finite_and_non_positive_prices_are_rejected():
    instrument = PaperInstrument("INFY", "NSE", "CASH", "INTRADAY")
    for price in ("NaN", "Infinity", 0, -1):
        with pytest.raises(ValueError):
            instrument.validate_price(price)
