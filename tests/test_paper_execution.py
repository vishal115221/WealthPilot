
import pytest

import paper_trading.execution as execution_module

from paper_trading.ledger import initialize_ledger, get_account
from paper_trading.execution import (
    _execute_paper_order,
    get_paper_positions,
    get_paper_orders,
    get_paper_trades,
)


@pytest.fixture
def paper_db(tmp_path):
    db_path = tmp_path / "paper.db"
    initialize_ledger(50_000, db_path)
    return db_path


def test_buy_order_deducts_cash_and_creates_position(paper_db):
    result = _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    account = get_account(paper_db)
    positions = get_paper_positions(paper_db)

    assert result["status"] == "FILLED"
    assert result["gross_value"] == 1000
    assert account["available_cash"] == 49_000
    assert positions[0]["symbol"] == "INFY"
    assert positions[0]["quantity"] == 10
    assert positions[0]["average_price"] == 100


def test_buy_fees_are_included_in_average_cost(paper_db):
    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0.01,
        db_path=paper_db,
    )

    position = get_paper_positions(paper_db)[0]

    assert position["average_price"] == 101


def test_sell_order_updates_cash_and_realized_pnl(paper_db):
    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    result = _execute_paper_order(
        "INFY", "NSE", "SELL", 5, 120,
        fee_rate=0,
        db_path=paper_db,
    )

    account = get_account(paper_db)
    position = get_paper_positions(paper_db)[0]

    assert result["realized_pnl"] == 100
    assert account["available_cash"] == 49_600
    assert account["realized_pnl"] == 100
    assert position["quantity"] == 5


def test_full_sell_closes_position(paper_db):
    _execute_paper_order(
        "TCS", "NSE", "BUY", 2, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    _execute_paper_order(
        "TCS", "NSE", "SELL", 2, 110,
        fee_rate=0,
        db_path=paper_db,
    )

    assert get_paper_positions(paper_db) == []


def test_sell_fee_is_deducted_from_realized_pnl(paper_db):
    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    result = _execute_paper_order(
        "INFY", "NSE", "SELL", 10, 110,
        fee_rate=0.01,
        db_path=paper_db,
    )

    # Gross profit = 100; sell fee = 11.
    assert result["realized_pnl"] == 89


def test_insufficient_cash_rejects_buy_without_changes(paper_db):
    with pytest.raises(ValueError, match="Insufficient paper trading cash"):
        _execute_paper_order(
            "INFY", "NSE", "BUY", 1000, 100,
            fee_rate=0,
            db_path=paper_db,
        )

    assert get_account(paper_db)["available_cash"] == 50_000
    assert get_paper_positions(paper_db) == []
    assert get_paper_orders(paper_db) == []


def test_cannot_sell_more_than_held(paper_db):
    _execute_paper_order(
        "INFY", "NSE", "BUY", 5, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    with pytest.raises(ValueError, match="Insufficient holdings"):
        _execute_paper_order(
            "INFY", "NSE", "SELL", 6, 110,
            fee_rate=0,
            db_path=paper_db,
        )

    assert get_paper_positions(paper_db)[0]["quantity"] == 5


def test_fractional_quantity_rejected_for_indian_equity(paper_db):
    with pytest.raises(ValueError, match="whole-share"):
        _execute_paper_order(
            "INFY", "NSE", "BUY", 1.5, 100,
            db_path=paper_db,
        )


def test_invalid_side_is_rejected(paper_db):
    with pytest.raises(ValueError, match="BUY or SELL"):
        _execute_paper_order(
            "INFY", "NSE", "HOLD", 1, 100,
            db_path=paper_db,
        )


def test_order_and_trade_history_are_recorded(paper_db):
    _execute_paper_order(
        "INFY", "NSE", "BUY", 2, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    orders = get_paper_orders(paper_db)
    trades = get_paper_trades(paper_db)

    assert len(orders) == 1
    assert len(trades) == 1
    assert orders[0]["status"] == "FILLED"
    assert trades[0]["symbol"] == "INFY"


def test_uninitialized_ledger_rejects_order(tmp_path):
    db_path = tmp_path / "uninitialized.db"

    with pytest.raises(RuntimeError, match="not initialized"):
        _execute_paper_order(
            "INFY", "NSE", "BUY", 1, 100,
            db_path=db_path,
        )
        
    
def test_sell_trade_records_realized_profit_in_paise(paper_db):
    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    _execute_paper_order(
        "INFY", "NSE", "SELL", 5, 120,
        fee_rate=0,
        db_path=paper_db,
    )

    trades = get_paper_trades(paper_db)
    sell_trade = next(trade for trade in trades if trade["side"] == "SELL")

    assert sell_trade["realized_pnl_paise"] == 10_000


def test_sell_trade_records_realized_loss_in_paise(paper_db):
    _execute_paper_order(
        "INFY", "NSE", "BUY", 10, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    _execute_paper_order(
        "INFY", "NSE", "SELL", 5, 80,
        fee_rate=0,
        db_path=paper_db,
    )

    trades = get_paper_trades(paper_db)
    sell_trade = next(trade for trade in trades if trade["side"] == "SELL")

    assert sell_trade["realized_pnl_paise"] == -10_000


def test_buy_trade_records_zero_realized_pnl(paper_db):
    _execute_paper_order(
        "INFY", "NSE", "BUY", 5, 100,
        fee_rate=0,
        db_path=paper_db,
    )

    trade = get_paper_trades(paper_db)[0]

    assert trade["side"] == "BUY"
    assert trade["realized_pnl_paise"] == 0
    



def test_public_execution_bypassing_safe_wrapper_is_not_exposed():
    assert not hasattr(execution_module, "execute_paper_order")
    assert callable(execution_module._execute_paper_order)
