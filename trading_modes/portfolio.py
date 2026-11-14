"""Mode-aware, read-only portfolio views for WealthPilot.

Paper data is read only from the paper ledger. Live data is read only from
broker snapshots. This module does not place, modify or cancel orders.
"""

import sqlite3
from pathlib import Path

from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_PAPER_DB_PATH
from paper_trading.ledger import _connect as _paper_connect
from paper_trading.ledger import get_account, initialize_ledger
from paper_trading.execution import (
    get_paper_orders,
    get_paper_positions,
    get_paper_trades,
)


STRATEGY_NAMES = ("INTRADAY", "SWING", "UNATTRIBUTED")


def _paper_strategy_summary(db_path):
    """Return realized trade P&L and open exposure grouped by strategy."""
    with _paper_connect(db_path) as connection:
        rows = connection.execute("""
            SELECT strategy, COALESCE(SUM(realized_pnl_paise), 0) AS realized_pnl_paise,
                   COUNT(*) AS trade_count
            FROM paper_trades
            GROUP BY strategy
        """).fetchall()
        positions = connection.execute("""
            SELECT strategy, COUNT(*) AS position_count,
                   COALESCE(SUM(quantity * average_price_paise), 0) AS deployed_cost_paise
            FROM paper_positions
            GROUP BY strategy
        """).fetchall()

    summary = {
        name: {
            "realized_pnl": 0.0,
            "trade_count": 0,
            "open_positions": 0,
            "deployed_cost": 0.0,
        }
        for name in STRATEGY_NAMES
    }
    for row in rows:
        name = row["strategy"] if row["strategy"] in summary else "UNATTRIBUTED"
        summary[name]["realized_pnl"] = row["realized_pnl_paise"] / 100
        summary[name]["trade_count"] = row["trade_count"]
    for row in positions:
        name = row["strategy"] if row["strategy"] in summary else "UNATTRIBUTED"
        summary[name]["open_positions"] = row["position_count"]
        summary[name]["deployed_cost"] = row["deployed_cost_paise"] / 100
    return summary


PAPER = "PAPER"
LIVE = "LIVE"


def _latest_paper_daily_pnl(db_path):
    path = Path(db_path)
    if not path.exists():
        return None
    with _paper_connect(path) as connection:
        table = connection.execute("""
            SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='paper_daily_pnl'
        """).fetchone()
        if table is None:
            return None
        columns = {
            item["name"]
            for item in connection.execute(
                "PRAGMA table_info(paper_daily_pnl)"
            ).fetchall()
        }
        baseline_at_column = "baseline_at" if "baseline_at" in columns else "NULL"
        baseline_type_column = (
            "baseline_type" if "baseline_type" in columns else "NULL"
        )
        row = connection.execute(f"""
            SELECT trading_day, opening_equity_paise, realized_pnl_paise,
                   unrealized_pnl_paise, {baseline_at_column} AS baseline_at,
                   {baseline_type_column} AS baseline_type, updated_at
            FROM paper_daily_pnl
            ORDER BY trading_day DESC
            LIMIT 1
        """).fetchone()
    if row is None:
        return None
    return {
        "trading_day": row["trading_day"],
        "opening_equity": row["opening_equity_paise"] / 100,
        "realized_pnl": row["realized_pnl_paise"] / 100,
        # The tracker stores the daily mark-to-market component here. It is
        # deliberately not labelled as lifetime/open-position unrealized P&L.
        "daily_mark_to_market_pnl": row["unrealized_pnl_paise"] / 100,
        "baseline_at": row["baseline_at"],
        "baseline_type": row["baseline_type"],
        "updated_at": row["updated_at"],
    }


def get_paper_portfolio(db_path=DEFAULT_PAPER_DB_PATH):
    """Return only simulated account data; never reads broker snapshots."""
    account = get_account(db_path)
    if account is None:
        return {
            "mode": PAPER,
            "available": False,
            "reason": "Paper account has not been initialized.",
            "account": None,
            "positions": [],
            "orders": [],
            "trades": [],
            "daily_pnl": None,
            "strategy_summary": {},
        }

    # Existing installations may still have the pre-attribution SQLite
    # schema. Run the idempotent ledger migration before reading strategy
    # columns. INSERT OR IGNORE preserves the existing account and balances.
    initialize_ledger(
        initial_capital=account["initial_capital"],
        db_path=db_path,
    )
    account = get_account(db_path)

    return {
        "mode": PAPER,
        "available": True,
        "reason": None,
        "account": account,
        "positions": get_paper_positions(db_path),
        "orders": get_paper_orders(db_path),
        "trades": get_paper_trades(db_path),
        "daily_pnl": _latest_paper_daily_pnl(db_path),
        "strategy_summary": _paper_strategy_summary(db_path),
    }


def _snapshot_entry(snapshots, dataset):
    snapshot = snapshots.get(dataset)
    if not isinstance(snapshot, dict):
        return {
            "payload": None,
            "status": "NO DATA",
            "last_good_at": None,
            "error_message": None,
        }

    payload = snapshot.get("payload")
    last_good_at = snapshot.get("last_good_at")
    if not last_good_at:
        payload = None

    return {
        "payload": payload,
        "status": snapshot.get("status", "UNKNOWN"),
        "last_good_at": last_good_at,
        "error_message": snapshot.get("error_message"),
    }


def _sum_numeric(rows, field):
    if not isinstance(rows, list):
        return None
    if not rows:
        return 0.0
    values = []
    for row in rows:
        if not isinstance(row, dict) or row.get(field) is None:
            return None
        try:
            value = float(row[field])
        except (TypeError, ValueError):
            return None
        if value != value or value in (float("inf"), float("-inf")):
            return None
        values.append(value)
    return round(sum(values), 2)


def _available_live_balance(margins):
    if not isinstance(margins, dict):
        return None
    equity = margins.get("equity")
    if not isinstance(equity, dict):
        return None
    available = equity.get("available")
    if not isinstance(available, dict):
        return None
    value = available.get("live_balance")
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def get_live_portfolio(snapshots, archived_orders=None, archived_trades=None):
    """Return broker-sourced live data and retained broker history.

    Archived history is preferred when present because the latest account
    snapshot is replaced on every sync cycle. Snapshot payloads remain a
    fallback for installations that have not populated the history archive.
    This function never reads the paper ledger for Live data.
    """
    snapshots = snapshots if isinstance(snapshots, dict) else {}
    datasets = {
        name: _snapshot_entry(snapshots, name)
        for name in ("margins", "positions", "holdings", "orders", "trades")
    }

    margins = datasets["margins"]["payload"]
    positions_payload = datasets["positions"]["payload"]
    holdings = datasets["holdings"]["payload"]
    orders = datasets["orders"]["payload"]
    trades = datasets["trades"]["payload"]

    if isinstance(archived_orders, list) and archived_orders:
        orders = archived_orders
    if isinstance(archived_trades, list) and archived_trades:
        trades = archived_trades

    net_positions = (
        positions_payload.get("net", [])
        if isinstance(positions_payload, dict) else None
    )
    day_positions = (
        positions_payload.get("day", [])
        if isinstance(positions_payload, dict) else None
    )

    return {
        "mode": LIVE,
        "available": any(item["payload"] is not None for item in datasets.values()),
        "reason": None if any(
            item["payload"] is not None for item in datasets.values()
        ) else "No successful live broker snapshots are available.",
        "available_balance": _available_live_balance(margins),
        "positions": net_positions,
        "day_positions": day_positions,
        "holdings": holdings if isinstance(holdings, list) else None,
        "orders": orders if isinstance(orders, list) else None,
        "trades": trades if isinstance(trades, list) else None,
        "history_available": bool(orders or trades),
        "position_pnl": {
            "realized": _sum_numeric(net_positions, "realised"),
            "unrealized": _sum_numeric(net_positions, "unrealised"),
            "total": _sum_numeric(net_positions, "pnl"),
        },
        # Holdings P&L is kept separate from positions to avoid accidental
        # double counting in the headline live P&L.
        "holdings_pnl": _sum_numeric(
            holdings if isinstance(holdings, list) else None, "pnl"
        ),
        "datasets": datasets,
        "execution_enabled": False,
    }
