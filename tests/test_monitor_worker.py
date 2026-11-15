from datetime import datetime
from zoneinfo import ZoneInfo

from paper_trading.ledger import initialize_ledger, get_paper_risk_audit
from paper_trading.monitor_worker import run_monitoring_cycle, _market_session_open


IST = ZoneInfo("Asia/Kolkata")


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
