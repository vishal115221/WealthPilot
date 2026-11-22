from datetime import date, datetime, timezone, timedelta

import pytest

from paper_trading.derivative_execution import execute_derivative_paper_order
from paper_trading.derivative_ledger import initialize_derivative_ledger
from paper_trading.derivative_performance import get_derivative_performance, mark_derivative_position
from paper_trading.instrument_models import PaperInstrument


NOW = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def allow_engine_unit_tests(monkeypatch):
    monkeypatch.setattr(
        "paper_trading.derivative_execution.require_capabilities",
        lambda *args, **kwargs: None,
    )


def option():
    return PaperInstrument(
        "NIFTY26DEC25000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="CALL",
    )


def quote(bid="99.95", ask="100.00"):
    return {"bid": bid, "ask": ask, "timestamp": NOW.isoformat()}


def test_mark_to_market_updates_open_option_and_performance(tmp_path):
    db = tmp_path / "derivative.db"
    initialize_derivative_ledger(500000, db)
    execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW, stop_price=90,
        fee_rate=0, db_path=db, strategy_version="opt-v1",
    )
    marked = mark_derivative_position(
        option(), mark_price=110, quote_timestamp=NOW.isoformat(),
        now=NOW, db_path=db,
    )
    report = get_derivative_performance(db_path=db)
    assert marked["mark_price"] == 110
    assert report["open_unrealized_pnl"] == 650
    assert report["unmarked_position_count"] == 0
    assert report["strategies"] == {}


def test_unmarked_positions_are_not_falsely_reported_as_zero_pnl(tmp_path):
    db = tmp_path / "derivative.db"
    initialize_derivative_ledger(500000, db)
    execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW, stop_price=90,
        fee_rate=0, db_path=db, strategy_version="opt-v1",
    )
    report = get_derivative_performance(db_path=db)
    assert report["open_unrealized_pnl"] == 0
    assert report["unmarked_position_count"] == 1
    assert report["open_positions"][0]["unrealized_pnl"] is None


def test_stale_mark_is_rejected_and_existing_mark_is_preserved(tmp_path):
    db = tmp_path / "derivative.db"
    initialize_derivative_ledger(500000, db)
    execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW, stop_price=90,
        fee_rate=0, db_path=db,
    )
    mark_derivative_position(
        option(), mark_price=105, quote_timestamp=NOW.isoformat(),
        now=NOW, db_path=db,
    )
    with pytest.raises(ValueError, match="stale"):
        mark_derivative_position(
            option(), mark_price=80,
            quote_timestamp=(NOW - timedelta(seconds=20)).isoformat(),
            now=NOW, db_path=db,
        )
    assert get_derivative_performance(db_path=db)["open_unrealized_pnl"] == 325



def test_closed_option_fill_is_attributed_to_strategy_version(tmp_path):
    db = tmp_path / "derivative.db"
    initialize_derivative_ledger(500000, db)
    execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW, stop_price=90,
        fee_rate=0, db_path=db, strategy_version="opt-v1",
    )
    execute_derivative_paper_order(
        option(), side="SELL", lots=1,
        quote={"bid": "110.00", "ask": "110.05", "timestamp": NOW.isoformat()},
        now=NOW, fee_rate=0, db_path=db, strategy_version="opt-v1",
    )
    report = get_derivative_performance(db_path=db)
    version = report["strategies"]["OPTIONS"]["opt-v1"]
    assert version["closed_fills"] == 1
    assert version["wins"] == 1
    assert version["realized_pnl"] == 650
