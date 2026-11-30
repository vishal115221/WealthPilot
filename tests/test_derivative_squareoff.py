from datetime import date, datetime, timedelta, timezone

import pytest

from paper_trading.derivative_execution import execute_derivative_paper_order
from paper_trading.derivative_ledger import (
    get_derivative_positions,
    initialize_derivative_ledger,
)
from paper_trading.derivative_squareoff import square_off_intraday_derivatives
from paper_trading.instrument_models import PaperInstrument


NOW = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)
CLOSE = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def allow_paper_execution(monkeypatch):
    monkeypatch.setattr(
        "paper_trading.derivative_execution.require_capabilities",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "paper_trading.derivative_execution.get_operating_mode",
        lambda **kwargs: "MANUAL",
    )


def instrument(style):
    return PaperInstrument(
        "NIFTY26DEC25000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="CALL", holding_style=style,
    )


def quote(now, bid="110.00", ask="110.05"):
    return {"bid": bid, "ask": ask, "timestamp": now.isoformat()}


def open_position(db, style):
    initialize_derivative_ledger(500000, db)
    execute_derivative_paper_order(
        instrument(style), side="BUY", lots=1,
        quote=quote(NOW, "99.95", "100.00"), now=NOW,
        stop_price=90, fee_rate=0, db_path=db,
    )


def test_squareoff_not_due_before_exchange_close(tmp_path):
    db = tmp_path / "paper.db"
    open_position(db, "INTRADAY")
    result = square_off_intraday_derivatives(
        now=CLOSE - timedelta(minutes=1), session_close_at=CLOSE,
        quotes_by_contract={}, db_path=db,
    )
    assert result["status"] == "NOT_DUE"
    assert len(get_derivative_positions(db)) == 1


def test_squareoff_closes_intraday_but_preserves_swing(tmp_path):
    db = tmp_path / "paper.db"
    initialize_derivative_ledger(500000, db)
    open_position(db, "INTRADAY")
    swing = PaperInstrument(
        "NIFTY26DEC25000PE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="PUT", holding_style="SWING",
    )
    execute_derivative_paper_order(
        swing, side="BUY", lots=1,
        quote=quote(NOW, "99.95", "100.00"), now=NOW,
        stop_price=90, fee_rate=0, db_path=db,
    )
    later = CLOSE + timedelta(minutes=1)
    intraday_key = instrument("INTRADAY").contract_key
    result = square_off_intraday_derivatives(
        now=later, session_close_at=CLOSE,
        quotes_by_contract={intraday_key: quote(later)},
        db_path=db,
    )
    remaining = get_derivative_positions(db)
    assert result["status"] == "COMPLETED"
    assert len(result["closed"]) == 1
    assert len(remaining) == 1
    assert remaining[0]["holding_style"] == "SWING"


def test_squareoff_missing_or_stale_quote_leaves_position_open(tmp_path):
    db = tmp_path / "paper.db"
    open_position(db, "INTRADAY")
    later = CLOSE + timedelta(minutes=1)
    result = square_off_intraday_derivatives(
        now=later, session_close_at=CLOSE,
        quotes_by_contract={instrument("INTRADAY").contract_key: quote(NOW)},
        db_path=db,
    )
    assert result["status"] == "PARTIAL"
    assert "stale" in result["failed"][0]["reason"]
    assert len(get_derivative_positions(db)) == 1


def test_squareoff_requires_timezone_aware_session_times(tmp_path):
    with pytest.raises(ValueError, match="timezone-aware"):
        square_off_intraday_derivatives(
            now=datetime(2026, 11, 23, 10),
            session_close_at=CLOSE,
            quotes_by_contract={},
            db_path=tmp_path / "paper.db",
        )
