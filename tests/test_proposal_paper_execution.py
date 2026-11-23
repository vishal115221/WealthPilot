from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import paper_trading.safe_execution as safe_execution
from paper_trading.ledger import initialize_ledger, get_account
from paper_trading.execution import get_paper_positions, get_paper_orders
from paper_trading.daily_pnl_tracker import capture_opening_baseline
from config.capabilities import initialize_registry
from trading_modes.trade_approval import (
    TradeProposal,
    create_trade_proposal,
    decide_trade_proposal,
    list_trade_proposals,
)


IST = ZoneInfo("Asia/Kolkata")
BASELINE_TIME = datetime(2026, 11, 13, 9, 15, 30, tzinfo=IST)
TEST_NOW = datetime(2026, 11, 13, 9, 16, 30, tzinfo=IST)


class CountingQuoteClient:
    def __init__(self, price=100, timestamp="2026-11-13 09:16:20"):
        self.price = price
        self.timestamp = timestamp
        self.calls = 0

    def quote(self, instruments):
        self.calls += 1
        return {
            instrument: {
                "last_price": self.price,
                "timestamp": self.timestamp,
            }
            for instrument in instruments
        }


@pytest.fixture
def execution_stores(tmp_path, monkeypatch):
    paper_db = tmp_path / "paper.db"
    approval_db = tmp_path / "approval.db"
    capability_db = tmp_path / "capabilities.db"
    initialize_registry(capability_db)
    initialize_ledger(50_000, db_path=paper_db)
    quotes = CountingQuoteClient()
    capture_opening_baseline(
        quotes,
        now=BASELINE_TIME,
        db_path=paper_db,
    )
    monkeypatch.setattr(
        safe_execution,
        "settings",
        SimpleNamespace(operating_mode="SEMI_AUTOMATED"),
    )
    monkeypatch.setattr(
        safe_execution, "get_operating_mode",
        lambda **kwargs: "SEMI_AUTOMATED",
    )
    return paper_db, approval_db, capability_db


def make_proposal(**overrides):
    values = {
        "symbol": "INFY",
        "strategy_id": "swing.breakout",
        "market": "NSE",
        "instrument_type": "CASH",
        "horizon": "SWING",
        "direction": "LONG",
        "score": 82,
        "entry": 100.0,
        "stop_loss": 95.0,
        "target": 110.0,
        "quantity": 10,
        "max_loss_inr": 50.0,
        "data_source": "Zerodha Kite historical candles",
        "data_as_of": "2026-11-13T09:15:00+05:30",
        "rationale": ("Daily breakout confirmation",),
        "risk_flags": (),
    }
    values.update(overrides)
    return TradeProposal(**values)


def approved_proposal(db_path, **overrides):
    created = create_trade_proposal(make_proposal(**overrides), db_path)
    decide_trade_proposal(
        created["proposal_id"],
        "APPROVE",
        decided_by="user",
        reason="Reviewed exact proposal",
        db_path=db_path,
    )
    return created["proposal_id"]


def test_approved_proposal_executes_once_and_records_order(execution_stores):
    paper_db, approval_db, capability_db = execution_stores
    proposal_id = approved_proposal(approval_db)
    quotes = CountingQuoteClient()

    result = safe_execution.execute_approved_proposal_paper_order(
        proposal_id,
        quotes,
        fee_rate=0,
        db_path=paper_db,
        approval_db_path=approval_db,
            capability_db_path=capability_db,
        now=TEST_NOW,
    )

    assert result["status"] == "FILLED"
    assert result["proposal_id"] == proposal_id
    assert result["proposal_execution_status"] == "EXECUTED"
    assert result["strategy"] == "SWING"
    assert len(get_paper_orders(paper_db)) == 1
    assert len(get_paper_positions(paper_db)) == 1
    assert get_account(paper_db)["available_cash"] == 49_000

    stored = list_trade_proposals(state="APPROVED", db_path=approval_db)[0]
    assert stored["execution_status"] == "EXECUTED"
    assert stored["execution_order_id"] == result["order_id"]
    assert stored["execution_performed"] is True


def test_retry_after_execution_does_not_create_duplicate_fill(execution_stores):
    paper_db, approval_db, capability_db = execution_stores
    proposal_id = approved_proposal(approval_db)
    quotes = CountingQuoteClient()

    first = safe_execution.execute_approved_proposal_paper_order(
        proposal_id, quotes, fee_rate=0, db_path=paper_db,
        approval_db_path=approval_db, capability_db_path=capability_db, now=TEST_NOW,
    )
    calls_after_first = quotes.calls

    second = safe_execution.execute_approved_proposal_paper_order(
        proposal_id, quotes, fee_rate=0, db_path=paper_db,
        approval_db_path=approval_db, capability_db_path=capability_db, now=TEST_NOW,
    )

    assert second["order_id"] == first["order_id"]
    assert second["duplicate"] is True
    assert quotes.calls == calls_after_first
    assert len(get_paper_orders(paper_db)) == 1
    assert len(get_paper_positions(paper_db)) == 1
    assert get_account(paper_db)["available_cash"] == 49_000


def test_unapproved_proposal_cannot_execute(execution_stores):
    paper_db, approval_db, capability_db = execution_stores
    created = create_trade_proposal(make_proposal(), approval_db)
    quotes = CountingQuoteClient()

    with pytest.raises(RuntimeError, match="must be APPROVED"):
        safe_execution.execute_approved_proposal_paper_order(
            created["proposal_id"], quotes, db_path=paper_db,
            approval_db_path=approval_db, capability_db_path=capability_db, now=TEST_NOW,
        )

    assert quotes.calls == 0
    assert get_paper_orders(paper_db) == []
    assert get_paper_positions(paper_db) == []


@pytest.mark.parametrize("mode", ["MANUAL", "FULLY_AUTOMATED"])
def test_approved_proposal_blocked_outside_semi_automated_mode(
    execution_stores, monkeypatch, mode
):
    paper_db, approval_db, capability_db = execution_stores
    proposal_id = approved_proposal(approval_db)
    quotes = CountingQuoteClient()
    monkeypatch.setattr(
        safe_execution, "settings",
        SimpleNamespace(operating_mode=mode),
    )
    monkeypatch.setattr(
        safe_execution, "get_operating_mode", lambda **kwargs: mode
    )

    with pytest.raises(RuntimeError, match=mode):
        safe_execution.execute_approved_proposal_paper_order(
            proposal_id, quotes, db_path=paper_db,
            approval_db_path=approval_db, capability_db_path=capability_db, now=TEST_NOW,
        )

    assert quotes.calls == 0
    assert get_paper_orders(paper_db) == []


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"direction": "SHORT"}, "Only LONG"),
        ({"horizon": "POSITIONAL"}, "Only INTRADAY and SWING"),
        ({"instrument_type": "FUTURE"}, "Only NSE cash-equity"),
    ],
)
def test_unsupported_proposal_shapes_are_blocked(
    execution_stores, overrides, message
):
    paper_db, approval_db, capability_db = execution_stores
    proposal_id = approved_proposal(approval_db, **overrides)
    quotes = CountingQuoteClient()

    with pytest.raises(ValueError, match=message):
        safe_execution.execute_approved_proposal_paper_order(
            proposal_id, quotes, db_path=paper_db,
            approval_db_path=approval_db, capability_db_path=capability_db, now=TEST_NOW,
        )

    assert quotes.calls == 0
    assert get_paper_orders(paper_db) == []


def test_stale_quote_failure_does_not_consume_approval_or_create_order(execution_stores):
    paper_db, approval_db, capability_db = execution_stores
    proposal_id = approved_proposal(approval_db)
    quotes = CountingQuoteClient(timestamp="2026-11-13 09:00:00")

    with pytest.raises(RuntimeError, match="Stale quote"):
        safe_execution.execute_approved_proposal_paper_order(
            proposal_id, quotes, db_path=paper_db,
            approval_db_path=approval_db, capability_db_path=capability_db, now=TEST_NOW,
        )

    stored = list_trade_proposals(state="APPROVED", db_path=approval_db)[0]
    assert stored["execution_status"] == "NOT_EXECUTED"
    assert get_paper_orders(paper_db) == []
    assert get_paper_positions(paper_db) == []


def test_retry_recovers_if_approval_status_update_was_interrupted(
    execution_stores, monkeypatch
):
    paper_db, approval_db, capability_db = execution_stores
    proposal_id = approved_proposal(approval_db)
    quotes = CountingQuoteClient()
    original_mark = safe_execution.mark_trade_proposal_executed

    def interrupted_mark(*args, **kwargs):
        raise OSError("simulated interruption after paper ledger commit")

    monkeypatch.setattr(
        safe_execution, "mark_trade_proposal_executed", interrupted_mark
    )
    with pytest.raises(OSError, match="simulated interruption"):
        safe_execution.execute_approved_proposal_paper_order(
            proposal_id, quotes, fee_rate=0, db_path=paper_db,
            approval_db_path=approval_db, capability_db_path=capability_db, now=TEST_NOW,
        )

    assert len(get_paper_orders(paper_db)) == 1
    assert list_trade_proposals(state="APPROVED", db_path=approval_db)[0][
        "execution_status"
    ] == "NOT_EXECUTED"

    monkeypatch.setattr(
        safe_execution, "mark_trade_proposal_executed", original_mark
    )
    recovered = safe_execution.execute_approved_proposal_paper_order(
        proposal_id, quotes, fee_rate=0, db_path=paper_db,
        approval_db_path=approval_db, capability_db_path=capability_db, now=TEST_NOW,
    )

    assert recovered["duplicate"] is True
    assert len(get_paper_orders(paper_db)) == 1
    assert len(get_paper_positions(paper_db)) == 1
    assert get_account(paper_db)["available_cash"] == 49_000
    assert list_trade_proposals(state="APPROVED", db_path=approval_db)[0][
        "execution_status"
    ] == "EXECUTED"

def test_stale_intraday_proposal_is_blocked_before_quote_or_order(execution_stores):
    paper_db, approval_db, capability_db = execution_stores
    proposal_id = approved_proposal(
        approval_db,
        horizon="INTRADAY",
        strategy_id="intraday.multi_timeframe",
        data_as_of="2026-11-13T08:50:00+05:30",
    )
    quotes = CountingQuoteClient()

    with pytest.raises(RuntimeError, match="proposal data is stale"):
        safe_execution.execute_approved_proposal_paper_order(
            proposal_id,
            quotes,
            db_path=paper_db,
            approval_db_path=approval_db,
            capability_db_path=capability_db,
            now=TEST_NOW,
        )

    assert quotes.calls == 0
    assert get_paper_orders(paper_db) == []
    assert list_trade_proposals(state="APPROVED", db_path=approval_db)[0][
        "execution_status"
    ] == "NOT_EXECUTED"


def test_executed_approval_without_matching_ledger_order_fails_closed(
    execution_stores
):
    paper_db, approval_db, capability_db = execution_stores
    proposal_id = approved_proposal(approval_db)
    from trading_modes.trade_approval import mark_trade_proposal_executed

    mark_trade_proposal_executed(proposal_id, 999, db_path=approval_db)
    quotes = CountingQuoteClient()

    with pytest.raises(RuntimeError, match="no matching paper ledger order"):
        safe_execution.execute_approved_proposal_paper_order(
            proposal_id,
            quotes,
            db_path=paper_db,
            approval_db_path=approval_db,
            capability_db_path=capability_db,
            now=TEST_NOW,
        )

    assert quotes.calls == 0
    assert get_paper_orders(paper_db) == []

