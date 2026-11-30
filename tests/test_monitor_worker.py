from datetime import datetime

import pytest
from zoneinfo import ZoneInfo

from paper_trading.ledger import initialize_ledger, get_paper_risk_audit
from paper_trading.monitor_worker import run_monitoring_cycle, _market_session_open


IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture(autouse=True)
def direct_paper_execution_uses_isolated_manual_mode(monkeypatch):
    # These worker tests seed positions through the direct manual paper API.
    # Production SEMI_AUTOMATED mode remains covered by authorization tests.
    monkeypatch.setattr(
        "paper_trading.derivative_execution.get_operating_mode",
        lambda **kwargs: "MANUAL",
    )


def test_worker_does_not_connect_to_broker_when_no_positions(tmp_path):
    db = tmp_path / "paper.db"
    initialize_ledger(60_000, db)

    result = run_monitoring_cycle(
        db_path=db,
        now=datetime(2026, 11, 16, 10, 0, tzinfo=IST),
    )

    assert result["status"] == "IDLE"
    assert result["positions"] == 0
    assert result["paper_only"] is True
    audit = get_paper_risk_audit(db_path=db)
    assert audit[0]["event_type"] == "WORKER_HEARTBEAT"


def test_worker_pauses_outside_regular_weekday_session():
    assert _market_session_open(datetime(2026, 11, 16, 10, 0, tzinfo=IST))
    assert not _market_session_open(datetime(2026, 11, 16, 8, 59, tzinfo=IST))
    assert not _market_session_open(datetime(2026, 11, 16, 15, 31, tzinfo=IST))
    assert not _market_session_open(datetime(2026, 11, 15, 10, 0, tzinfo=IST))


def test_worker_requires_explicit_opt_in():
    import pytest
    from paper_trading.monitor_worker import main

    with pytest.raises(SystemExit):
        main()



def test_offline_monitor_self_test_tightens_stop_in_isolated_ledger():
    from paper_trading.monitor_worker import run_offline_self_test

    result = run_offline_self_test()

    assert result["status"] == "SELF_TEST_PASSED"
    assert result["initial_stop"] == 95.0
    assert result["new_stop"] == 105.0
    assert result["paper_only"] is True
    assert result["broker_orders_placed"] == 0



def _open_test_derivative(db, style="INTRADAY"):
    from datetime import date, timedelta
    from paper_trading.derivative_ledger import initialize_derivative_ledger
    from paper_trading.derivative_execution import execute_derivative_paper_order
    from paper_trading.instrument_models import PaperInstrument

    instrument = PaperInstrument(
        "NIFTY26DEC25000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="CALL", holding_style=style,
    )
    initialize_derivative_ledger(500000, db)
    entry_at = datetime(2026, 11, 16, 15, 20, tzinfo=IST)
    execute_derivative_paper_order(
        instrument, side="BUY", lots=1,
        quote={"bid": "99.95", "ask": "100.00", "timestamp": entry_at.isoformat()},
        now=entry_at, stop_price=90, fee_rate=0, db_path=db,
    )
    return instrument


def test_derivative_only_worker_closes_intraday_in_preclose_window(tmp_path, monkeypatch):
    from paper_trading.derivative_ledger import get_derivative_positions
    from paper_trading.monitor_worker import run_monitoring_cycle

    monkeypatch.setattr("paper_trading.derivative_execution.require_capabilities",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr("config.capabilities.require_capability",
                        lambda *args, **kwargs: None)
    db = tmp_path / "derivatives-only.db"
    instrument = _open_test_derivative(db)
    now = datetime(2026, 11, 16, 15, 26, tzinfo=IST)
    close_at = datetime(2026, 11, 16, 15, 30, tzinfo=IST)

    result = run_monitoring_cycle(
        db_path=db,
        now=now,
        derivative_session_close_provider=lambda exchange, day: close_at,
        derivative_quote_fetcher=lambda client, positions: {
            instrument.contract_key: {
                "bid": "110.00", "ask": "110.05",
                "timestamp": now.isoformat(),
            }
        },
    )

    assert result["derivative_squareoff"]["status"] == "COMPLETED", result["derivative_squareoff"]
    assert len(result["derivative_squareoff"]["closed"]) == 1
    assert get_derivative_positions(db) == []
    assert result["paper_only"] is True
    assert result["broker_orders_placed"] == 0


def test_derivative_squareoff_waits_until_five_minute_buffer(tmp_path, monkeypatch):
    from paper_trading.derivative_ledger import get_derivative_positions
    from paper_trading.monitor_worker import run_monitoring_cycle

    monkeypatch.setattr("paper_trading.derivative_execution.require_capabilities",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr("config.capabilities.require_capability",
                        lambda *args, **kwargs: None)
    db = tmp_path / "derivatives-only.db"
    _open_test_derivative(db)
    now = datetime(2026, 11, 16, 15, 24, tzinfo=IST)
    close_at = datetime(2026, 11, 16, 15, 30, tzinfo=IST)
    fetch_calls = []

    result = run_monitoring_cycle(
        db_path=db,
        now=now,
        derivative_session_close_provider=lambda exchange, day: close_at,
        derivative_quote_fetcher=lambda client, positions: fetch_calls.append(True) or {},
    )

    assert result["derivative_squareoff"]["status"] == "NOT_DUE"
    assert fetch_calls == []
    assert len(get_derivative_positions(db)) == 1


def test_derivative_squareoff_leaves_position_open_when_quote_missing(tmp_path, monkeypatch):
    from paper_trading.derivative_ledger import get_derivative_positions
    from paper_trading.monitor_worker import run_monitoring_cycle

    monkeypatch.setattr("paper_trading.derivative_execution.require_capabilities",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr("config.capabilities.require_capability",
                        lambda *args, **kwargs: None)
    db = tmp_path / "derivatives-only.db"
    _open_test_derivative(db)
    now = datetime(2026, 11, 16, 15, 26, tzinfo=IST)
    close_at = datetime(2026, 11, 16, 15, 30, tzinfo=IST)

    result = run_monitoring_cycle(
        db_path=db,
        now=now,
        derivative_session_close_provider=lambda exchange, day: close_at,
        derivative_quote_fetcher=lambda client, positions: {},
    )

    assert result["derivative_squareoff"]["status"] == "PARTIAL", result["derivative_squareoff"]
    assert len(result["derivative_squareoff"]["failed"]) == 1
    assert len(get_derivative_positions(db)) == 1


def test_derivative_squareoff_never_closes_swing_positions(tmp_path, monkeypatch):
    from paper_trading.derivative_ledger import get_derivative_positions
    from paper_trading.monitor_worker import run_monitoring_cycle

    monkeypatch.setattr("paper_trading.derivative_execution.require_capabilities",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr("config.capabilities.require_capability",
                        lambda *args, **kwargs: None)
    db = tmp_path / "derivatives-only.db"
    _open_test_derivative(db, style="SWING")
    now = datetime(2026, 11, 16, 15, 26, tzinfo=IST)
    close_at = datetime(2026, 11, 16, 15, 30, tzinfo=IST)
    fetch_calls = []

    result = run_monitoring_cycle(
        db_path=db,
        now=now,
        derivative_session_close_provider=lambda exchange, day: close_at,
        derivative_quote_fetcher=lambda client, positions: fetch_calls.append(True) or {},
    )

    assert result["derivative_squareoff"]["status"] == "IDLE"
    assert fetch_calls == []
    remaining = get_derivative_positions(db)
    assert len(remaining) == 1
    assert remaining[0]["holding_style"] == "SWING"



def test_derivative_squareoff_buffer_is_validated(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="1 to 30 minutes"):
        run_monitoring_cycle(
            db_path=tmp_path / "paper.db",
            now=datetime(2026, 11, 16, 15, 26, tzinfo=IST),
            derivative_squareoff_buffer_minutes=0,
        )


def test_market_calendar_exposes_timezone_aware_nfo_session_close():
    import pandas as pd
    from datetime import date, timezone
    from data.market_calendar import MarketCalendarService

    class FakeCalendar:
        def schedule(self, *, start_date, end_date):
            return pd.DataFrame({
                "market_close": [pd.Timestamp("2026-11-16 10:00:00", tz="UTC")]
            })

    service = MarketCalendarService(lambda name: FakeCalendar())
    close_at = service.session_close_at("NFO", date(2026, 11, 16))

    assert close_at.tzinfo is not None
    assert close_at.astimezone(timezone.utc).isoformat() == "2026-11-16T10:00:00+00:00"



def test_main_monitor_runs_derivative_daily_risk_cycle_when_subledger_exists(tmp_path):
    from paper_trading.derivative_ledger import (
        get_derivative_daily_risk,
        initialize_derivative_ledger,
    )

    db = tmp_path / "combined-paper.db"
    initialize_ledger(60000, db)
    initialize_derivative_ledger(db_path=db)
    now = datetime(2026, 11, 24, 9, 20, tzinfo=IST)

    result = run_monitoring_cycle(db_path=db, now=now)

    assert result["derivative_risk"]["status"] == "COMPLETED"
    assert result["derivative_risk"]["baseline"]["opening_equity"] == 60000
    assert result["derivative_risk"]["daily_risk"]["breached"] is False
    assert get_derivative_daily_risk("2026-11-24", db)["breached"] is False
    assert result["broker_orders_placed"] == 0
