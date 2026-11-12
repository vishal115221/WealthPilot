
import pytest

from paper_trading.ledger import initialize_ledger, get_account
from paper_trading.execution import get_paper_positions
from paper_trading.safe_execution import execute_approved_paper_order


@pytest.fixture
def paper_db(tmp_path):
    db_path = tmp_path / "safe_execution.db"
    initialize_ledger(50_000, db_path=db_path)
    return db_path


def test_approved_order_executes(paper_db):
    result = execute_approved_paper_order(
        symbol="INFY",
        exchange="NSE",
        quantity=50,
        entry_price=100,
        stop_price=95,
        daily_pnl=0,
        fee_rate=0,
        db_path=paper_db,
    )

    assert result["status"] == "FILLED"
    assert result["quantity"] == 50
    assert result["risk_check"]["approved"] is True

    account = get_account(paper_db)
    assert account["available_cash"] == 45_000


def test_excessive_quantity_is_rejected(paper_db):
    with pytest.raises(ValueError, match="exceeds risk limit"):
        execute_approved_paper_order(
            "INFY", "NSE", 51, 100, 95,
            daily_pnl=0,
            db_path=paper_db,
        )

    assert get_account(paper_db)["available_cash"] == 50_000
    assert get_paper_positions(paper_db) == []


def test_daily_loss_limit_rejects_order(paper_db):
    with pytest.raises(ValueError, match="daily loss limit"):
        execute_approved_paper_order(
            "INFY", "NSE", 10, 100, 95,
            daily_pnl=-500,
            db_path=paper_db,
        )

    assert get_paper_positions(paper_db) == []


def test_fourth_open_position_is_rejected(paper_db):
    for symbol in ("INFY", "TCS", "RELIANCE"):
        execute_approved_paper_order(
            symbol, "NSE", 1, 100, 95,
            daily_pnl=0,
            fee_rate=0,
            db_path=paper_db,
        )

    with pytest.raises(ValueError, match="Maximum concurrent"):
        execute_approved_paper_order(
            "HDFCBANK", "NSE", 1, 100, 95,
            daily_pnl=0,
            db_path=paper_db,
        )

    assert len(get_paper_positions(paper_db)) == 3


def test_adding_to_existing_position_is_allowed(paper_db):
    execute_approved_paper_order(
        "INFY", "NSE", 10, 100, 95,
        daily_pnl=0,
        fee_rate=0,
        db_path=paper_db,
    )

    execute_approved_paper_order(
        "TCS", "NSE", 10, 100, 95,
        daily_pnl=0,
        fee_rate=0,
        db_path=paper_db,
    )

    execute_approved_paper_order(
        "RELIANCE", "NSE", 10, 100, 95,
        daily_pnl=0,
        fee_rate=0,
        db_path=paper_db,
    )

    result = execute_approved_paper_order(
        "INFY", "NSE", 5, 100, 95,
        daily_pnl=0,
        fee_rate=0,
        db_path=paper_db,
    )

    assert result["status"] == "FILLED"
    assert len(get_paper_positions(paper_db)) == 3


def test_uninitialized_account_is_rejected(tmp_path):
    db_path = tmp_path / "empty.db"

    with pytest.raises(RuntimeError, match="not initialized"):
        execute_approved_paper_order(
            "INFY", "NSE", 1, 100, 95,
            daily_pnl=0,
            db_path=db_path,
        )


def test_invalid_daily_pnl_is_rejected(paper_db):
    with pytest.raises(ValueError):
        execute_approved_paper_order(
            "INFY", "NSE", 1, 100, 95,
            daily_pnl=float("nan"),
            db_path=paper_db,
        )
