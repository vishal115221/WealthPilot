import sqlite3

from trading_modes.execution_reconciliation import reconcile_paper_executions


def make_db(path, statements, rows=()):
    with sqlite3.connect(path) as conn:
        for statement in statements:
            conn.execute(statement)
        for statement, values in rows:
            conn.execute(statement, values)


def test_reconciliation_reports_consistent_and_interrupted_cash_records(tmp_path):
    cash = tmp_path / "cash.db"
    ledger = tmp_path / "ledger.db"
    make_db(cash, [
        """CREATE TABLE trade_proposals (
            proposal_id TEXT PRIMARY KEY, state TEXT, execution_status TEXT,
            execution_order_id INTEGER, created_at TEXT
        )"""
    ], [
        ("INSERT INTO trade_proposals VALUES(?,?,?,?,?)",
         ("a" * 64, "APPROVED", "EXECUTED", 11, "2026-11-24")),
        ("INSERT INTO trade_proposals VALUES(?,?,?,?,?)",
         ("b" * 64, "APPROVED", "EXECUTING", None, "2026-11-24")),
        ("INSERT INTO trade_proposals VALUES(?,?,?,?,?)",
         ("c" * 64, "APPROVED", "NOT_EXECUTED", None, "2026-11-24")),
    ])
    make_db(ledger, [
        """CREATE TABLE paper_proposal_executions (
            proposal_id TEXT PRIMARY KEY, order_id INTEGER
        )""",
        """CREATE TABLE paper_derivative_proposal_executions (
            proposal_id TEXT PRIMARY KEY, order_id INTEGER
        )""",
    ], [
        ("INSERT INTO paper_proposal_executions VALUES(?,?)", ("a" * 64, 11)),
        ("INSERT INTO paper_proposal_executions VALUES(?,?)", ("b" * 64, 12)),
    ])

    result = reconcile_paper_executions(
        cash_approval_db_path=cash,
        derivative_approval_db_path=tmp_path / "missing-derivative.db",
        paper_ledger_db_path=ledger,
    )

    assert result["read_only"] is True
    assert result["total_proposals"] == 3
    by_id = {row["proposal_id"]: row for row in result["records"]}
    assert by_id["a" * 64]["reconciliation_status"] == "CONSISTENT_EXECUTED"
    assert by_id["b" * 64]["reconciliation_status"] == "LEDGER_COMMITTED_APPROVAL_NOT_SYNCED"
    assert by_id["c" * 64]["reconciliation_status"] == "APPROVED_NOT_EXECUTED"


def test_reconciliation_flags_missing_ledger_and_order_id_mismatch(tmp_path):
    derivative = tmp_path / "derivative.db"
    ledger = tmp_path / "ledger.db"
    make_db(derivative, [
        """CREATE TABLE derivative_trade_proposals (
            proposal_id TEXT PRIMARY KEY, state TEXT, execution_status TEXT,
            execution_order_id INTEGER, created_at TEXT
        )"""
    ], [
        ("INSERT INTO derivative_trade_proposals VALUES(?,?,?,?,?)",
         ("d" * 64, "APPROVED", "EXECUTED", 21, "2026-11-24")),
        ("INSERT INTO derivative_trade_proposals VALUES(?,?,?,?,?)",
         ("e" * 64, "APPROVED", "EXECUTED", 22, "2026-11-24")),
    ])
    make_db(ledger, [
        """CREATE TABLE paper_derivative_proposal_executions (
            proposal_id TEXT PRIMARY KEY, order_id INTEGER
        )""",
    ], [
        ("INSERT INTO paper_derivative_proposal_executions VALUES(?,?)",
         ("e" * 64, 23)),
    ])

    result = reconcile_paper_executions(
        cash_approval_db_path=tmp_path / "missing-cash.db",
        derivative_approval_db_path=derivative,
        paper_ledger_db_path=ledger,
    )
    by_id = {row["proposal_id"]: row for row in result["records"]}
    assert by_id["d" * 64]["reconciliation_status"] == "APPROVAL_EXECUTED_LEDGER_MISSING"
    assert by_id["e" * 64]["reconciliation_status"] == "ORDER_ID_MISMATCH"


def test_reconciliation_is_read_only_and_does_not_create_missing_databases(tmp_path):
    missing_cash = tmp_path / "missing-cash.db"
    missing_derivative = tmp_path / "missing-derivative.db"
    missing_ledger = tmp_path / "missing-ledger.db"

    result = reconcile_paper_executions(
        cash_approval_db_path=missing_cash,
        derivative_approval_db_path=missing_derivative,
        paper_ledger_db_path=missing_ledger,
    )

    assert result == {
        "read_only": True,
        "total_proposals": 0,
        "counts": {},
        "records": [],
    }
    assert not missing_cash.exists()
    assert not missing_derivative.exists()
    assert not missing_ledger.exists()


def test_reconciliation_never_updates_approval_or_ledger_rows(tmp_path):
    cash = tmp_path / "cash.db"
    ledger = tmp_path / "ledger.db"
    make_db(cash, [
        """CREATE TABLE trade_proposals (
            proposal_id TEXT PRIMARY KEY, state TEXT, execution_status TEXT,
            execution_order_id INTEGER, created_at TEXT
        )"""
    ], [
        ("INSERT INTO trade_proposals VALUES(?,?,?,?,?)",
         ("f" * 64, "APPROVED", "EXECUTING", None, "2026-11-24")),
    ])
    make_db(ledger, [
        """CREATE TABLE paper_proposal_executions (
            proposal_id TEXT PRIMARY KEY, order_id INTEGER
        )""",
    ])

    reconcile_paper_executions(
        cash_approval_db_path=cash,
        derivative_approval_db_path=tmp_path / "missing-derivative.db",
        paper_ledger_db_path=ledger,
    )

    with sqlite3.connect(cash) as conn:
        row = conn.execute(
            "SELECT state, execution_status, execution_order_id FROM trade_proposals"
        ).fetchone()
    assert row == ("APPROVED", "EXECUTING", None)


def test_reconciliation_reports_ledger_markers_without_visible_approval(tmp_path):
    cash = tmp_path / "cash.db"
    ledger = tmp_path / "ledger.db"
    make_db(cash, [
        """CREATE TABLE trade_proposals (
            proposal_id TEXT PRIMARY KEY, state TEXT, execution_status TEXT,
            execution_order_id INTEGER, created_at TEXT
        )"""
    ], [
        ("INSERT INTO trade_proposals VALUES(?,?,?,?,?)",
         ("a" * 64, "APPROVED", "EXECUTED", 31, "2026-11-24")),
    ])
    make_db(ledger, [
        """CREATE TABLE paper_proposal_executions (
            proposal_id TEXT PRIMARY KEY, order_id INTEGER
        )""",
        """CREATE TABLE paper_derivative_proposal_executions (
            proposal_id TEXT PRIMARY KEY, order_id INTEGER
        )""",
    ], [
        ("INSERT INTO paper_proposal_executions VALUES(?,?)", ("a" * 64, 31)),
        ("INSERT INTO paper_proposal_executions VALUES(?,?)", ("b" * 64, 32)),
        ("INSERT INTO paper_derivative_proposal_executions VALUES(?,?)", ("c" * 64, 33)),
    ])

    result = reconcile_paper_executions(
        cash_approval_db_path=cash,
        derivative_approval_db_path=tmp_path / "missing-derivative.db",
        paper_ledger_db_path=ledger,
    )

    orphan_rows = {
        row["proposal_id"]: row for row in result["records"]
        if row["reconciliation_status"] == "LEDGER_MARKER_WITHOUT_VISIBLE_APPROVAL"
    }
    assert set(orphan_rows) == {"b" * 64, "c" * 64}
    assert orphan_rows["b" * 64]["approval_store_available"] is True
    assert orphan_rows["c" * 64]["approval_store_available"] is False
    assert orphan_rows["b" * 64]["ledger_order_id"] == 32
    assert orphan_rows["c" * 64]["ledger_order_id"] == 33
    assert result["total_proposals"] == 3
