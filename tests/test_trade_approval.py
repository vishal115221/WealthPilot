import pytest

from trading_modes.trade_approval import (
    TradeProposal,
    create_trade_proposal,
    decide_trade_proposal,
    list_pending_notifications,
    list_trade_proposals,
    get_approved_trade_proposal,
    mark_trade_proposal_executed,
)


def proposal(**overrides):
    values = {
        "symbol": "INFY",
        "strategy_id": "swing.breakout",
        "market": "NSE",
        "instrument_type": "CASH",
        "horizon": "SWING",
        "direction": "LONG",
        "score": 82,
        "entry": 1500.0,
        "stop_loss": 1460.0,
        "target": 1580.0,
        "quantity": 2,
        "max_loss_inr": 80.0,
        "data_source": "Zerodha Kite historical candles",
        "data_as_of": "2026-11-20T10:00:00+05:30",
        "rationale": ("Daily breakout confirmation", "Relative volume above baseline"),
        "risk_flags": (),
    }
    values.update(overrides)
    return TradeProposal(**values)


def test_create_proposal_queues_notification_and_is_pending(tmp_path):
    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)
    assert created["state"] == "PENDING"
    assert created["execution_performed"] is False
    rows = list_trade_proposals(db_path=db)
    assert rows[0]["proposal"]["symbol"] == "INFY"
    notifications = list_pending_notifications(db_path=db)
    assert notifications[0]["event_type"] == "TRADE_PROPOSAL_PENDING"


def test_approval_records_consent_but_never_executes(tmp_path):
    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)
    result = decide_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="user", reason="Reviewed",
        db_path=db,
    )
    assert result["state"] == "APPROVED"
    assert result["execution_performed"] is False
    assert list_trade_proposals(state="PENDING", db_path=db) == []
    assert list_trade_proposals(state="APPROVED", db_path=db)[0]["decided_by"] == "user"


def test_reject_proposal_is_terminal(tmp_path):
    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)
    result = decide_trade_proposal(
        created["proposal_id"], "REJECT", decided_by="user", db_path=db,
    )
    assert result["state"] == "REJECTED"
    with pytest.raises(RuntimeError):
        decide_trade_proposal(created["proposal_id"], "APPROVE", decided_by="user", db_path=db)


def test_options_require_contract_and_legs(tmp_path):
    with pytest.raises(ValueError, match="contract metadata"):
        create_trade_proposal(proposal(instrument_type="OPTION"), tmp_path / "approvals.db")


def test_non_zerodha_source_is_rejected():
    with pytest.raises(ValueError, match="Zerodha"):
        proposal(data_source="Yahoo Finance").to_record()


def test_invalid_market_is_rejected():
    with pytest.raises(ValueError, match="NSE"):
        proposal(market="NASDAQ").to_record()


def test_identical_pending_proposal_does_not_duplicate_notification(tmp_path):
    db = tmp_path / "approvals.db"
    first = create_trade_proposal(proposal(), db)
    second = create_trade_proposal(proposal(), db)
    assert first["proposal_id"] == second["proposal_id"]
    assert first["state"] == second["state"] == "PENDING"
    assert len(list_pending_notifications(db_path=db)) == 1


def test_rejected_proposal_can_be_recreated_without_new_pending_notification(tmp_path):
    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)
    decide_trade_proposal(created["proposal_id"], "REJECT", decided_by="user", db_path=db)
    recreated = create_trade_proposal(proposal(), db)
    assert recreated["state"] == "REJECTED"
    assert len(list_pending_notifications(db_path=db)) == 2

def test_approved_proposal_can_be_loaded_without_execution(tmp_path):
    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)
    decide_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="user", db_path=db
    )

    result = get_approved_trade_proposal(created["proposal_id"], db_path=db)
    assert result["state"] == "APPROVED"
    assert result["proposal"]["symbol"] == "INFY"
    assert result["execution_status"] == "NOT_EXECUTED"


def test_pending_proposal_cannot_be_loaded_for_execution(tmp_path):
    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)

    with pytest.raises(RuntimeError, match="must be APPROVED"):
        get_approved_trade_proposal(created["proposal_id"], db_path=db)


def test_approved_proposal_payload_hash_is_verified(tmp_path):
    import sqlite3

    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)
    decide_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="user", db_path=db
    )
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE trade_proposals SET payload_json=? WHERE proposal_id=?",
            ('{"symbol":"TAMPERED"}', created["proposal_id"]),
        )

    with pytest.raises(RuntimeError, match="integrity check failed"):
        get_approved_trade_proposal(created["proposal_id"], db_path=db)


def test_mark_proposal_executed_is_idempotent_for_same_order(tmp_path):
    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)
    decide_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="user", db_path=db
    )

    first = mark_trade_proposal_executed(
        created["proposal_id"], 42, db_path=db
    )
    second = mark_trade_proposal_executed(
        created["proposal_id"], 42, db_path=db
    )

    assert first["execution_status"] == "EXECUTED"
    assert second["order_id"] == 42
    assert list_trade_proposals(state="APPROVED", db_path=db)[0][
        "execution_order_id"
    ] == 42


def test_mark_proposal_executed_rejects_different_order_id(tmp_path):
    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)
    decide_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="user", db_path=db
    )
    mark_trade_proposal_executed(created["proposal_id"], 42, db_path=db)

    with pytest.raises(RuntimeError, match="different paper order"):
        mark_trade_proposal_executed(
            created["proposal_id"], 43, db_path=db
        )




def test_listing_expired_cash_proposal_releases_shared_capital_reservation(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from paper_trading.capital_reservations import reserve_proposal_capital
    from paper_trading.ledger import initialize_ledger

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_ledger(500000, ledger_db)
    created = create_trade_proposal(proposal(), approval_db)
    reserve_proposal_capital(created["proposal_id"], "CASH", 3000, db_path=ledger_db)

    rows = list_trade_proposals(
        state="EXPIRED", db_path=approval_db,
        now=datetime.now(timezone.utc) + timedelta(seconds=901),
        ledger_db_path=ledger_db,
    )

    assert rows[0]["proposal_id"] == created["proposal_id"]
    with sqlite3.connect(ledger_db) as conn:
        status = conn.execute(
            "SELECT status FROM paper_capital_reservations WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert status == "RELEASED"


def test_approving_expired_cash_proposal_is_blocked_and_releases_reservation(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from paper_trading.capital_reservations import reserve_proposal_capital
    from paper_trading.ledger import initialize_ledger

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_ledger(500000, ledger_db)
    created = create_trade_proposal(proposal(), approval_db)
    reserve_proposal_capital(created["proposal_id"], "CASH", 3000, db_path=ledger_db)

    with pytest.raises(RuntimeError, match="approval window has elapsed"):
        decide_trade_proposal(
            created["proposal_id"], "APPROVE", decided_by="user",
            db_path=approval_db, ledger_db_path=ledger_db,
            now=datetime.now(timezone.utc) + timedelta(seconds=901),
        )

    assert list_trade_proposals(state="EXPIRED", db_path=approval_db)[0]["proposal_id"] == created["proposal_id"]
    with sqlite3.connect(ledger_db) as conn:
        status = conn.execute(
            "SELECT status FROM paper_capital_reservations WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert status == "RELEASED"



def test_loading_expired_approved_cash_proposal_for_execution_is_blocked(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from paper_trading.capital_reservations import reserve_proposal_capital
    from paper_trading.ledger import initialize_ledger

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_ledger(500000, ledger_db)
    created = create_trade_proposal(proposal(), approval_db)
    decide_trade_proposal(created["proposal_id"], "APPROVE", decided_by="test", db_path=approval_db)
    reserve_proposal_capital(created["proposal_id"], "CASH", 3000, db_path=ledger_db)

    with pytest.raises(RuntimeError, match="approval window has elapsed"):
        get_approved_trade_proposal(
            created["proposal_id"], db_path=approval_db,
            now=datetime.now(timezone.utc) + timedelta(seconds=901),
            ledger_db_path=ledger_db,
        )

    with sqlite3.connect(ledger_db) as conn:
        status = conn.execute(
            "SELECT status FROM paper_capital_reservations WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert status == "RELEASED"



def test_unreserved_cash_proposal_is_rejected_fail_closed(tmp_path):
    from trading_modes.trade_approval import fail_unreserved_trade_proposal

    db = tmp_path / "approvals.db"
    created = create_trade_proposal(proposal(), db)
    assert fail_unreserved_trade_proposal(
        created["proposal_id"], "Insufficient unreserved shared Paper cash.",
        db_path=db,
    ) is True
    row = list_trade_proposals(state="REJECTED", db_path=db)[0]
    assert row["proposal_id"] == created["proposal_id"]
    assert "Capital reservation failed" in row["decision_reason"]
