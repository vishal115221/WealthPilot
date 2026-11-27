from datetime import date, datetime, timezone

import pytest

from paper_trading.instrument_models import PaperInstrument
from paper_trading.derivative_ledger import initialize_derivative_ledger, get_derivative_account
from trading_modes.derivative_trade_approval import (
    DerivativeTradeProposal,
    create_derivative_trade_proposal,
    decide_derivative_trade_proposal,
    execute_approved_derivative_paper_proposal,
    initialize_derivative_approval_store,
    list_derivative_trade_proposals,
)


NOW = datetime.now(timezone.utc).replace(microsecond=0)


def option():
    return PaperInstrument(
        "NIFTY26DEC25000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="CALL",
    )


def proposal():
    return DerivativeTradeProposal(
        instrument=option(), lots=1, stop_price="90.00",
        data_source="Zerodha Kite market data",
        data_as_of=NOW.isoformat(),
        rationale=("Daily and intraday trend alignment",),
        risk_flags=("Paper research only",),
    )


def test_proposal_is_persisted_immutable_and_deduplicated(tmp_path):
    db = tmp_path / "approvals.db"
    first = create_derivative_trade_proposal(proposal(), db)
    second = create_derivative_trade_proposal(proposal(), db)
    assert first["proposal_id"] == second["proposal_id"]
    assert first["state"] == second["state"] == "PENDING"
    rows = list_derivative_trade_proposals(db_path=db)
    assert len(rows) == 1
    assert rows[0]["proposal"]["instrument_kind"] == "OPTION"
    assert rows[0]["execution_status"] == "NOT_EXECUTED"


def test_approval_store_migrates_existing_rows_to_expired_state_support(tmp_path):
    import hashlib
    import json
    import sqlite3

    db = tmp_path / "legacy-approvals.db"
    payload = proposal().to_record()
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    proposal_id = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE derivative_trade_proposals (
            proposal_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('PENDING','APPROVED','REJECTED')),
            execution_status TEXT NOT NULL DEFAULT 'NOT_EXECUTED'
              CHECK(execution_status IN ('NOT_EXECUTED','EXECUTING','EXECUTED')),
            execution_order_id INTEGER, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, decided_by TEXT, decision_reason TEXT
        )""")
        conn.execute(
            "INSERT INTO derivative_trade_proposals "
            "(proposal_id,payload_json,state,created_at,updated_at) VALUES(?,?,'PENDING',?,?)",
            (proposal_id, encoded, NOW.isoformat(), NOW.isoformat()),
        )

    initialize_derivative_approval_store(db)
    with sqlite3.connect(db) as conn:
        schema = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='derivative_trade_proposals'"
        ).fetchone()[0]
        saved = conn.execute(
            "SELECT proposal_id,state FROM derivative_trade_proposals WHERE proposal_id=?",
            (proposal_id,),
        ).fetchone()

    assert "'EXPIRED'" in schema
    assert saved == (proposal_id, "PENDING")


def test_stale_pending_proposal_expires_when_listed(tmp_path):
    from datetime import timedelta

    db = tmp_path / "approvals.db"
    created = create_derivative_trade_proposal(proposal(), db)
    stale_now = NOW + timedelta(seconds=901)

    rows = list_derivative_trade_proposals(
        state="EXPIRED", db_path=db, now=stale_now,
    )

    assert len(rows) == 1
    assert rows[0]["proposal_id"] == created["proposal_id"]
    assert rows[0]["state"] == "EXPIRED"
    assert "older than 900 seconds" in rows[0]["decision_reason"]


def test_listing_expired_proposal_releases_shared_capital_reservation(tmp_path):
    import sqlite3
    from datetime import timedelta
    from paper_trading.capital_reservations import reserve_proposal_capital
    from paper_trading.ledger import initialize_ledger

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_ledger(500000, ledger_db)
    created = create_derivative_trade_proposal(proposal(), approval_db)
    reserve_proposal_capital(
        created["proposal_id"], "FNO", 10000, db_path=ledger_db,
    )

    rows = list_derivative_trade_proposals(
        state="EXPIRED", db_path=approval_db,
        now=NOW + timedelta(seconds=901), ledger_db_path=ledger_db,
    )

    assert rows[0]["proposal_id"] == created["proposal_id"]
    with sqlite3.connect(ledger_db) as conn:
        status = conn.execute(
            "SELECT status FROM paper_capital_reservations WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert status == "RELEASED"


def test_stale_pending_proposal_cannot_be_approved(tmp_path):
    from datetime import timedelta

    db = tmp_path / "approvals.db"
    created = create_derivative_trade_proposal(proposal(), db)
    with pytest.raises(RuntimeError, match="Proposal expired"):
        decide_derivative_trade_proposal(
            created["proposal_id"], "APPROVE", decided_by="user",
            db_path=db, now=NOW + timedelta(seconds=901),
        )
    row = list_derivative_trade_proposals(
        state="EXPIRED", db_path=db, now=NOW + timedelta(seconds=901),
    )[0]
    assert row["execution_status"] == "NOT_EXECUTED"


def test_stale_approved_proposal_cannot_execute(tmp_path):
    from datetime import timedelta

    db = tmp_path / "approvals.db"
    ledger = tmp_path / "ledger.db"
    initialize_derivative_ledger(500000, ledger)
    created = create_derivative_trade_proposal(proposal(), db)
    decide_derivative_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="user",
        db_path=db, now=NOW,
    )
    with pytest.raises(RuntimeError, match="Proposal expired"):
        execute_approved_derivative_paper_proposal(
            created["proposal_id"],
            quote={"bid": "99.95", "ask": "100.00", "timestamp": NOW.isoformat()},
            now=NOW + timedelta(seconds=901),
            db_path=db, ledger_db_path=ledger,
        )
    row = list_derivative_trade_proposals(
        state="EXPIRED", db_path=db, now=NOW + timedelta(seconds=901),
    )[0]
    assert row["execution_status"] == "NOT_EXECUTED"
    assert get_derivative_account(ledger)["available_cash"] == 500000


def test_rejected_proposal_cannot_execute(tmp_path):
    db = tmp_path / "approvals.db"
    created = create_derivative_trade_proposal(proposal(), db)
    decide_derivative_trade_proposal(
        created["proposal_id"], "REJECT", decided_by="user", db_path=db,
    )
    with pytest.raises(RuntimeError, match="APPROVED"):
        execute_approved_derivative_paper_proposal(
            created["proposal_id"], quote={}, now=NOW, db_path=db,
        )
    assert list_derivative_trade_proposals(state="REJECTED", db_path=db)[0]["execution_status"] == "NOT_EXECUTED"


def test_approval_is_consent_only_and_execution_revalidates_capabilities(tmp_path, monkeypatch):
    from paper_trading import derivative_execution

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_derivative_ledger(500000, ledger_db)
    created = create_derivative_trade_proposal(proposal(), approval_db)
    decided = decide_derivative_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="user", db_path=approval_db,
    )
    assert decided["execution_performed"] is False
    monkeypatch.setattr(derivative_execution, "require_capabilities", lambda *a, **k: None)
    monkeypatch.setattr(derivative_execution, "get_operating_mode", lambda **kwargs: "SEMI_AUTOMATED")
    result = execute_approved_derivative_paper_proposal(
        created["proposal_id"],
        quote={"bid": "99.95", "ask": "100.00", "timestamp": NOW.isoformat()},
        now=NOW, fee_rate=0, db_path=approval_db, ledger_db_path=ledger_db,
    )
    assert result["status"] == "FILLED"
    assert result["execution_status"] == "EXECUTED"
    assert get_derivative_account(ledger_db)["available_cash"] == 493500
    row = list_derivative_trade_proposals(state="APPROVED", db_path=approval_db)[0]
    assert row["execution_status"] == "EXECUTED"
    assert row["execution_order_id"] == result["order_id"]


def test_duplicate_execution_is_blocked(tmp_path, monkeypatch):
    from paper_trading import derivative_execution

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_derivative_ledger(500000, ledger_db)
    created = create_derivative_trade_proposal(proposal(), approval_db)
    decide_derivative_trade_proposal(created["proposal_id"], "APPROVE", decided_by="user", db_path=approval_db)
    monkeypatch.setattr(derivative_execution, "require_capabilities", lambda *a, **k: None)
    monkeypatch.setattr(derivative_execution, "get_operating_mode", lambda **kwargs: "SEMI_AUTOMATED")
    args = dict(
        quote={"bid": "99.95", "ask": "100.00", "timestamp": NOW.isoformat()},
        now=NOW, fee_rate=0, db_path=approval_db, ledger_db_path=ledger_db,
    )
    first = execute_approved_derivative_paper_proposal(created["proposal_id"], **args)
    second = execute_approved_derivative_paper_proposal(created["proposal_id"], **args)
    assert second["order_id"] == first["order_id"]
    assert second["duplicate"] is True
    assert get_derivative_account(ledger_db)["available_cash"] == 493500


def test_approved_proposal_still_requires_semi_automated_mode(tmp_path, monkeypatch):
    from paper_trading import derivative_execution
    from trading_modes.operating_policy import OperatingModeError

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_derivative_ledger(500000, ledger_db)
    created = create_derivative_trade_proposal(proposal(), approval_db)
    decide_derivative_trade_proposal(created["proposal_id"], "APPROVE", decided_by="user", db_path=approval_db)
    monkeypatch.setattr(derivative_execution, "require_capabilities", lambda *a, **k: None)
    monkeypatch.setattr(derivative_execution, "get_operating_mode", lambda **kwargs: "MANUAL")
    with pytest.raises(OperatingModeError):
        execute_approved_derivative_paper_proposal(
            created["proposal_id"],
            quote={"bid": "99.95", "ask": "100.00", "timestamp": NOW.isoformat()},
            now=NOW, fee_rate=0, db_path=approval_db, ledger_db_path=ledger_db,
        )
    assert get_derivative_account(ledger_db)["available_cash"] == 500000


def test_futures_proposal_requires_margin_estimate(tmp_path):
    future = PaperInstrument(
        "NIFTY26DEC", "NFO", "FUTURE", "FUTURES",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
    )
    candidate = DerivativeTradeProposal(
        instrument=future, lots=1, stop_price="24950",
        data_source="Zerodha", data_as_of=NOW.isoformat(),
        rationale=("Trend continuation",),
    )
    with pytest.raises(ValueError, match="margin per lot"):
        candidate.to_record()


def test_options_approval_to_paper_fill_full_integration(tmp_path):
    """Exercise persisted mode, real capability gates, fresh quote and ledger."""
    import sqlite3
    from paper_trading.derivative_ledger import get_derivative_positions
    from trading_modes.runtime_settings import set_operating_mode

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    capability_db = tmp_path / "capabilities.db"
    runtime_db = tmp_path / "runtime.db"
    initialize_derivative_ledger(500000, ledger_db)
    set_operating_mode("SEMI_AUTOMATED", db_path=runtime_db)

    created = create_derivative_trade_proposal(proposal(), approval_db)
    approved = decide_derivative_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="integration-test",
        db_path=approval_db,
    )
    assert approved == {
        "proposal_id": created["proposal_id"],
        "state": "APPROVED",
        "execution_performed": False,
    }
    assert get_derivative_account(ledger_db)["available_cash"] == 500000

    # Deliberately differs from the scanner's 100.00 indicative premium:
    # the fill must use the fresh ask of 100.05.
    result = execute_approved_derivative_paper_proposal(
        created["proposal_id"],
        quote={"bid": "100.00", "ask": "100.05", "timestamp": NOW.isoformat()},
        now=NOW, db_path=approval_db, ledger_db_path=ledger_db,
        capability_db_path=capability_db, runtime_db_path=runtime_db,
    )

    assert result["status"] == "FILLED"
    assert result["fill_source"] == "ASK"
    assert result["fill_price"] == 100.05
    assert result["fees"] == 6.5
    assert result["execution_status"] == "EXECUTED"
    assert get_derivative_account(ledger_db)["available_cash"] == 493490.25
    positions = get_derivative_positions(ledger_db)
    assert len(positions) == 1
    assert positions[0]["lots"] == 1
    assert positions[0]["quantity"] == 65
    assert positions[0]["stop_price_paise"] == 9000
    assert positions[0]["execution_managed"] == 1

    with sqlite3.connect(ledger_db) as conn:
        order = conn.execute(
            "SELECT side, lots, quantity, price_paise, fees_paise, status "
            "FROM paper_derivative_orders"
        ).fetchone()
        trade_count = conn.execute(
            "SELECT COUNT(*) FROM paper_derivative_trades"
        ).fetchone()[0]
    assert order == ("BUY", 1, 65, 10005, 650, "FILLED")
    assert trade_count == 1
    saved = list_derivative_trade_proposals(state="APPROVED", db_path=approval_db)[0]
    assert saved["execution_status"] == "EXECUTED"
    assert saved["execution_order_id"] == result["order_id"]


@pytest.mark.parametrize(
    "quote, message",
    [
        ({"bid": "99.95", "ask": "100.00", "timestamp": "2026-11-23T09:59:00+00:00"}, "stale"),
        ({"bid": "95.00", "ask": "105.00", "timestamp": NOW.isoformat()}, "spread"),
        ({"bid": "99.95", "ask": "100.00", "timestamp": "2026-11-23T10:00:00"}, "timezone"),
    ],
)
def test_invalid_fresh_quote_does_not_mutate_ledger_and_proposal_can_retry(
    tmp_path, monkeypatch, quote, message,
):
    from paper_trading import derivative_execution

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_derivative_ledger(500000, ledger_db)
    created = create_derivative_trade_proposal(proposal(), approval_db)
    decide_derivative_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="user", db_path=approval_db,
    )
    monkeypatch.setattr(derivative_execution, "require_capabilities", lambda *a, **k: None)
    monkeypatch.setattr(derivative_execution, "get_operating_mode", lambda **kwargs: "SEMI_AUTOMATED")

    with pytest.raises(ValueError, match=message):
        execute_approved_derivative_paper_proposal(
            created["proposal_id"], quote=quote, now=NOW,
            fee_rate=0, db_path=approval_db, ledger_db_path=ledger_db,
        )
    assert get_derivative_account(ledger_db)["available_cash"] == 500000
    assert list_derivative_trade_proposals(state="APPROVED", db_path=approval_db)[0]["execution_status"] == "NOT_EXECUTED"



def test_crash_after_ledger_commit_recovers_same_fill_without_duplicate(tmp_path, monkeypatch):
    import sqlite3
    from paper_trading import derivative_execution
    from paper_trading.derivative_execution import (
        _DERIVATIVE_ENTRY_AUTHORIZATION_TOKEN,
        execute_derivative_paper_order,
    )
    from trading_modes.operating_policy import EntryPath

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_derivative_ledger(500000, ledger_db)
    created = create_derivative_trade_proposal(proposal(), approval_db)
    decide_derivative_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="user", db_path=approval_db,
    )
    monkeypatch.setattr(derivative_execution, "require_capabilities", lambda *a, **k: None)
    monkeypatch.setattr(derivative_execution, "get_operating_mode", lambda **kwargs: "SEMI_AUTOMATED")

    # Simulate a process that committed the Paper order but died before
    # updating the separate approval database.
    committed = execute_derivative_paper_order(
        option(), side="BUY", lots=1,
        quote={"bid": "99.95", "ask": "100.00", "timestamp": NOW.isoformat()},
        now=NOW, stop_price=90, fee_rate=0, db_path=ledger_db,
        entry_path=EntryPath.APPROVAL,
        authorization_token=_DERIVATIVE_ENTRY_AUTHORIZATION_TOKEN,
        proposal_id=created["proposal_id"],
    )
    with sqlite3.connect(approval_db) as conn:
        conn.execute(
            "UPDATE derivative_trade_proposals SET execution_status='EXECUTING' WHERE proposal_id=?",
            (created["proposal_id"],),
        )

    recovered = execute_approved_derivative_paper_proposal(
        created["proposal_id"],
        quote={"bid": "98.00", "ask": "98.05", "timestamp": NOW.isoformat()},
        now=NOW, fee_rate=0, db_path=approval_db, ledger_db_path=ledger_db,
    )

    assert recovered["order_id"] == committed["order_id"]
    assert recovered["duplicate"] is True
    assert recovered["execution_status"] == "EXECUTED"
    assert get_derivative_account(ledger_db)["available_cash"] == 493500
    with sqlite3.connect(ledger_db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_derivative_orders").fetchone()[0] == 1
    row = list_derivative_trade_proposals(state="APPROVED", db_path=approval_db)[0]
    assert row["execution_status"] == "EXECUTED"
    assert row["execution_order_id"] == committed["order_id"]



def test_execution_claim_expiry_releases_fno_reservation(tmp_path, monkeypatch):
    import sqlite3
    from datetime import timedelta
    from paper_trading.capital_reservations import reserve_proposal_capital
    from paper_trading.derivative_ledger import initialize_derivative_ledger

    approval_db = tmp_path / "approvals.db"
    ledger_db = tmp_path / "ledger.db"
    initialize_derivative_ledger(500000, ledger_db)
    created = create_derivative_trade_proposal(proposal(), approval_db)
    decide_derivative_trade_proposal(
        created["proposal_id"], "APPROVE", decided_by="test", db_path=approval_db,
    )
    reserve_proposal_capital(
        created["proposal_id"], "FNO", 10000, db_path=ledger_db,
    )

    with pytest.raises(RuntimeError, match="older than"):
        execute_approved_derivative_paper_proposal(
            created["proposal_id"],
            quote={"bid": "99.95", "ask": "100.00", "timestamp": NOW.isoformat()},
            now=NOW + timedelta(seconds=901), db_path=approval_db,
            ledger_db_path=ledger_db,
        )

    assert list_derivative_trade_proposals(
        state="EXPIRED", db_path=approval_db,
        now=NOW + timedelta(seconds=901), ledger_db_path=ledger_db,
    )[0]["proposal_id"] == created["proposal_id"]
    with sqlite3.connect(ledger_db) as conn:
        status = conn.execute(
            "SELECT status FROM paper_capital_reservations WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert status == "RELEASED"



def test_unreserved_fno_proposal_is_rejected_fail_closed(tmp_path):
    from trading_modes.derivative_trade_approval import fail_unreserved_derivative_proposal

    db = tmp_path / "approvals.db"
    created = create_derivative_trade_proposal(proposal(), db)
    assert fail_unreserved_derivative_proposal(
        created["proposal_id"], "Insufficient unreserved shared Paper cash.",
        db_path=db,
    ) is True
    row = list_derivative_trade_proposals(state="REJECTED", db_path=db)[0]
    assert row["proposal_id"] == created["proposal_id"]
    assert "Capital reservation failed" in row["decision_reason"]
