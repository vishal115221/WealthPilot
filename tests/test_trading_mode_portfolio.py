import pytest

from paper_trading.execution import _execute_paper_order
from paper_trading.ledger import initialize_ledger
from trading_modes.portfolio import (
    get_live_portfolio,
    get_paper_portfolio,
)


def test_paper_view_reads_only_paper_ledger(tmp_path):
    paper_db = tmp_path / "paper.db"
    initialize_ledger(50_000, paper_db)
    _execute_paper_order(
        "INFY", "NSE", "BUY", 2, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    portfolio = get_paper_portfolio(paper_db)

    assert portfolio["mode"] == "PAPER"
    assert portfolio["available"] is True
    assert portfolio["account"]["initial_capital"] == 50_000
    assert portfolio["account"]["available_cash"] == 49_800
    assert portfolio["positions"][0]["symbol"] == "INFY"
    assert len(portfolio["orders"]) == 1
    assert len(portfolio["trades"]) == 1
    assert portfolio["daily_pnl"] is None


def test_uninitialized_paper_view_does_not_fallback_to_live(tmp_path):
    portfolio = get_paper_portfolio(tmp_path / "missing-paper.db")

    assert portfolio["mode"] == "PAPER"
    assert portfolio["available"] is False
    assert portfolio["account"] is None
    assert portfolio["positions"] == []
    assert portfolio["orders"] == []
    assert portfolio["trades"] == []


def test_live_view_reads_only_broker_snapshots():
    snapshots = {
        "margins": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": {
                "equity": {
                    "available": {"live_balance": 12345.67}
                }
            },
        },
        "positions": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": {
                "net": [
                    {"tradingsymbol": "INFY", "realised": 120, "unrealised": 30, "pnl": 150},
                    {"tradingsymbol": "TCS", "realised": -20, "unrealised": 5, "pnl": -15},
                ],
                "day": [],
            },
        },
        "holdings": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": [{"tradingsymbol": "WIPRO", "pnl": 75}],
        },
        "orders": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": [{"order_id": "LIVE-1"}],
        },
        "trades": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": [{"trade_id": "LIVE-1"}],
        },
    }

    portfolio = get_live_portfolio(snapshots)

    assert portfolio["mode"] == "LIVE"
    assert portfolio["available"] is True
    assert portfolio["available_balance"] == 12345.67
    assert portfolio["position_pnl"] == {
        "realized": 100.0,
        "unrealized": 35.0,
        "total": 135.0,
    }
    assert portfolio["holdings_pnl"] == 75.0
    assert portfolio["orders"][0]["order_id"] == "LIVE-1"
    assert portfolio["trades"][0]["trade_id"] == "LIVE-1"
    assert portfolio["execution_enabled"] is False


def test_live_view_does_not_fallback_to_paper_data():
    portfolio = get_live_portfolio({})

    assert portfolio["mode"] == "LIVE"
    assert portfolio["available"] is False
    assert portfolio["available_balance"] is None
    assert portfolio["positions"] is None
    assert portfolio["orders"] is None
    assert portfolio["trades"] is None
    assert portfolio["reason"]


def test_live_view_marks_last_good_snapshot_after_sync_failure():
    snapshots = {
        "positions": {
            "status": "ERROR",
            "error_message": "temporary broker timeout",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": {"net": [{"tradingsymbol": "INFY", "pnl": 25}]},
        }
    }

    portfolio = get_live_portfolio(snapshots)

    assert portfolio["available"] is True
    assert portfolio["positions"][0]["tradingsymbol"] == "INFY"
    assert portfolio["datasets"]["positions"]["status"] == "ERROR"
    assert portfolio["datasets"]["positions"]["error_message"] == "temporary broker timeout"


def test_live_view_does_not_invent_pnl_when_fields_are_missing():
    portfolio = get_live_portfolio({
        "positions": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": {"net": [{"tradingsymbol": "INFY"}]},
        }
    })

    assert portfolio["position_pnl"]["realized"] is None
    assert portfolio["position_pnl"]["unrealized"] is None
    assert portfolio["position_pnl"]["total"] is None


def test_live_view_ignores_payload_without_successful_timestamp():
    portfolio = get_live_portfolio({
        "orders": {
            "status": "ERROR",
            "last_good_at": None,
            "payload": [{"order_id": "SHOULD-NOT-SHOW"}],
        }
    })

    assert portfolio["available"] is False
    assert portfolio["orders"] is None



def test_live_view_prefers_archived_history_over_latest_snapshot():
    snapshots = {
        "orders": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": [{"order_id": "TODAY-1"}],
        },
        "trades": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": [{"trade_id": "TODAY-TRADE-1"}],
        },
    }

    portfolio = get_live_portfolio(
        snapshots,
        archived_orders=[
            {"order_id": "YESTERDAY-1"},
            {"order_id": "TODAY-1"},
        ],
        archived_trades=[
            {"trade_id": "YESTERDAY-TRADE-1"},
            {"trade_id": "TODAY-TRADE-1"},
        ],
    )

    assert [row["order_id"] for row in portfolio["orders"]] == [
        "YESTERDAY-1", "TODAY-1"
    ]
    assert [row["trade_id"] for row in portfolio["trades"]] == [
        "YESTERDAY-TRADE-1", "TODAY-TRADE-1"
    ]
    assert portfolio["history_available"] is True


def test_live_history_remains_available_without_current_account_snapshots():
    portfolio = get_live_portfolio(
        {},
        archived_orders=[{"order_id": "OLD-ORDER"}],
        archived_trades=[{"trade_id": "OLD-TRADE"}],
    )

    assert portfolio["mode"] == "LIVE"
    assert portfolio["available"] is False
    assert portfolio["history_available"] is True
    assert portfolio["positions"] is None
    assert portfolio["orders"] == [{"order_id": "OLD-ORDER"}]
    assert portfolio["trades"] == [{"trade_id": "OLD-TRADE"}]


def test_live_view_falls_back_to_snapshot_history_when_archive_is_empty():
    snapshots = {
        "orders": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": [{"order_id": "SNAPSHOT-ORDER"}],
        },
        "trades": {
            "status": "OK",
            "last_good_at": "2026-11-13T10:00:00+00:00",
            "payload": [{"trade_id": "SNAPSHOT-TRADE"}],
        },
    }

    portfolio = get_live_portfolio(
        snapshots,
        archived_orders=[],
        archived_trades=[],
    )

    assert portfolio["orders"] == [{"order_id": "SNAPSHOT-ORDER"}]
    assert portfolio["trades"] == [{"trade_id": "SNAPSHOT-TRADE"}]
    assert portfolio["history_available"] is True
