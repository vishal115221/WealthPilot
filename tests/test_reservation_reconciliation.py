import sqlite3
from datetime import date, datetime, timezone

from paper_trading.ledger import initialize_ledger
from paper_trading.capital_reservations import reserve_proposal_capital
from paper_trading.reservation_reconciliation import (
    reconcile_proposal_capital_reservations,
)
from trading_modes.trade_approval import (
    TradeProposal,
    create_trade_proposal,
    initialize_approval_store,
)
from trading_modes.derivative_trade_approval import (
    DerivativeTradeProposal,
    create_derivative_trade_proposal,
    initialize_derivative_approval_store,
)
from paper_trading.instrument_models import PaperInstrument


def cash_proposal():
    return TradeProposal(
        symbol="INFY", strategy_id="reconcile.test", market="NSE",
        instrument_type="CASH", horizon="SWING", direction="LONG",
        score=80, entry=100.0, stop_loss=95.0, target=110.0,
        quantity=1, max_loss_inr=5.0, data_source="Zerodha Kite",
        data_as_of=datetime.now(timezone.utc).isoformat(),
        rationale=("Reconciliation test",), risk_flags=(),
    )


def fno_proposal():
    instrument = PaperInstrument(
        "NIFTY26DEC25000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="CALL",
    )
    return DerivativeTradeProposal(
        instrument=instrument, lots=1, stop_price="90.00",
        data_source="Zerodha Kite",
        data_as_of=datetime.now(timezone.utc).isoformat(),
        rationale=("Reconciliation test",), risk_flags=(),
    )


def _stores(tmp_path):
    cash_db = tmp_path / "cash.db"
    fno_db = tmp_path / "fno.db"
    ledger_db = tmp_path / "paper.db"
    initialize_approval_store(cash_db)
    initialize_derivative_approval_store(fno_db)
    initialize_ledger(100000, ledger_db)
    return cash_db, fno_db, ledger_db


def test_reconciliation_rejects_unreserved_cash_proposal(tmp_path):
    cash_db, fno_db, ledger_db = _stores(tmp_path)
    created = create_trade_proposal(cash_proposal(), cash_db)

    result = reconcile_proposal_capital_reservations(
        cash_approval_db_path=cash_db,
        fno_approval_db_path=fno_db,
        ledger_db_path=ledger_db,
    )

    assert result["ok"] is True
    assert result["issues"][0]["type"] == "UNRESERVED_ACTIVE_PROPOSAL"
    assert result["actions"][0]["action"] == "REJECTED_UNRESERVED_PROPOSAL"
    with sqlite3.connect(cash_db) as conn:
        state = conn.execute(
            "SELECT state FROM trade_proposals WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert state == "REJECTED"


def test_reconciliation_releases_orphan_and_terminal_reservations(tmp_path):
    cash_db, fno_db, ledger_db = _stores(tmp_path)
    orphan_id = "a" * 64
    terminal = create_trade_proposal(cash_proposal(), cash_db)
    reserve_proposal_capital(orphan_id, "CASH", 100, db_path=ledger_db)
    reserve_proposal_capital(terminal["proposal_id"], "CASH", 200, db_path=ledger_db)
    with sqlite3.connect(cash_db) as conn:
        conn.execute(
            "UPDATE trade_proposals SET state='REJECTED' WHERE proposal_id=?",
            (terminal["proposal_id"],),
        )

    result = reconcile_proposal_capital_reservations(
        cash_approval_db_path=cash_db,
        fno_approval_db_path=fno_db,
        ledger_db_path=ledger_db,
    )

    assert result["ok"] is True
    with sqlite3.connect(ledger_db) as conn:
        statuses = dict(conn.execute(
            "SELECT proposal_id,status FROM paper_capital_reservations"
        ).fetchall())
    assert statuses[orphan_id] == "RELEASED"
    assert statuses[terminal["proposal_id"]] == "RELEASED"


def test_reconciliation_consumes_executed_reservation(tmp_path):
    cash_db, fno_db, ledger_db = _stores(tmp_path)
    created = create_trade_proposal(cash_proposal(), cash_db)
    reserve_proposal_capital(created["proposal_id"], "CASH", 100, db_path=ledger_db)
    with sqlite3.connect(cash_db) as conn:
        conn.execute(
            "UPDATE trade_proposals SET state='APPROVED',execution_status='EXECUTED' "
            "WHERE proposal_id=?",
            (created["proposal_id"],),
        )

    result = reconcile_proposal_capital_reservations(
        cash_approval_db_path=cash_db,
        fno_approval_db_path=fno_db,
        ledger_db_path=ledger_db,
    )
    with sqlite3.connect(ledger_db) as conn:
        status = conn.execute(
            "SELECT status FROM paper_capital_reservations WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert result["ok"] is True
    assert status == "CONSUMED"


def test_reconciliation_does_not_release_executing_proposal_reservation(tmp_path):
    cash_db, fno_db, ledger_db = _stores(tmp_path)
    created = create_trade_proposal(cash_proposal(), cash_db)
    reserve_proposal_capital(created["proposal_id"], "CASH", 100, db_path=ledger_db)
    with sqlite3.connect(cash_db) as conn:
        conn.execute(
            "UPDATE trade_proposals SET state='APPROVED',execution_status='EXECUTING' "
            "WHERE proposal_id=?",
            (created["proposal_id"],),
        )

    result = reconcile_proposal_capital_reservations(
        cash_approval_db_path=cash_db,
        fno_approval_db_path=fno_db,
        ledger_db_path=ledger_db,
    )
    with sqlite3.connect(ledger_db) as conn:
        status = conn.execute(
            "SELECT status FROM paper_capital_reservations WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert result["ok"] is True
    assert result["issues"] == []
    assert status == "ACTIVE"


def test_reconciliation_reports_executing_proposal_without_reservation(tmp_path):
    cash_db, fno_db, ledger_db = _stores(tmp_path)
    created = create_trade_proposal(cash_proposal(), cash_db)
    with sqlite3.connect(cash_db) as conn:
        conn.execute(
            "UPDATE trade_proposals SET state='APPROVED',execution_status='EXECUTING' "
            "WHERE proposal_id=?",
            (created["proposal_id"],),
        )

    result = reconcile_proposal_capital_reservations(
        cash_approval_db_path=cash_db,
        fno_approval_db_path=fno_db,
        ledger_db_path=ledger_db,
    )
    assert result["ok"] is False
    assert result["issues"][0]["type"] == "EXECUTING_WITHOUT_ACTIVE_RESERVATION"
    with sqlite3.connect(cash_db) as conn:
        state = conn.execute(
            "SELECT state,execution_status FROM trade_proposals WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()
    assert state == ("APPROVED", "EXECUTING")


def test_reconciliation_rejects_unreserved_approved_cash_proposal(tmp_path):
    cash_db, fno_db, ledger_db = _stores(tmp_path)
    created = create_trade_proposal(cash_proposal(), cash_db)
    with sqlite3.connect(cash_db) as conn:
        conn.execute(
            "UPDATE trade_proposals SET state='APPROVED' WHERE proposal_id=?",
            (created["proposal_id"],),
        )

    result = reconcile_proposal_capital_reservations(
        cash_approval_db_path=cash_db,
        fno_approval_db_path=fno_db,
        ledger_db_path=ledger_db,
    )

    assert result["ok"] is True
    assert result["actions"][0]["action"] == "REJECTED_UNRESERVED_PROPOSAL"
    with sqlite3.connect(cash_db) as conn:
        state = conn.execute(
            "SELECT state FROM trade_proposals WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert state == "REJECTED"


def test_reconciliation_rejects_unreserved_approved_fno_proposal(tmp_path):
    cash_db, fno_db, ledger_db = _stores(tmp_path)
    created = create_derivative_trade_proposal(fno_proposal(), fno_db)
    with sqlite3.connect(fno_db) as conn:
        conn.execute(
            "UPDATE derivative_trade_proposals SET state='APPROVED' WHERE proposal_id=?",
            (created["proposal_id"],),
        )

    result = reconcile_proposal_capital_reservations(
        cash_approval_db_path=cash_db,
        fno_approval_db_path=fno_db,
        ledger_db_path=ledger_db,
    )

    assert result["ok"] is True
    assert result["actions"][0]["action"] == "REJECTED_UNRESERVED_PROPOSAL"
    with sqlite3.connect(fno_db) as conn:
        state = conn.execute(
            "SELECT state FROM derivative_trade_proposals WHERE proposal_id=?",
            (created["proposal_id"],),
        ).fetchone()[0]
    assert state == "REJECTED"
