import sqlite3

from app.manual_paper_ticket import _load_manual_fno_positions
from paper_trading.ledger import initialize_ledger


def test_manual_fno_position_lookup_initializes_schema_on_existing_shared_account(tmp_path):
    db = tmp_path / "paper.db"
    initialize_ledger(50000, db_path=db)

    assert _load_manual_fno_positions(db) == []

    with sqlite3.connect(db) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }

    assert "paper_derivative_positions" in tables
    assert "paper_derivative_orders" in tables
    assert "paper_derivative_trades" in tables


def test_manual_fno_position_lookup_does_not_create_a_separate_account(tmp_path):
    db = tmp_path / "paper.db"
    initialize_ledger(50000, db_path=db)

    _load_manual_fno_positions(db)

    with sqlite3.connect(db) as connection:
        account_count = connection.execute(
            "SELECT COUNT(*) FROM paper_account"
        ).fetchone()[0]
        separate_fno_account = connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='paper_derivative_account'"
        ).fetchone()

    assert account_count == 1
    assert separate_fno_account is None
