"""SQLite-backed monthly budget guard for external AI usage.

Amounts are tracked in paise. This module does not call an AI provider.
Callers must reserve an estimate before making a provider request and settle
or release that reservation afterwards.
"""

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import sqlite3
from uuid import uuid4


DEFAULT_MONTHLY_BUDGET_INR = Decimal("3000.00")
DEFAULT_DB_PATH = Path("data") / "ai_usage.db"


def _to_paise(value, field):
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite non-negative amount.")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} must be a finite non-negative amount.")
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{field} must be a finite non-negative amount.")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class AIBudgetExceededError(RuntimeError):
    """Raised when a new AI request would exceed the configured monthly cap."""


class AIBudget:
    """Atomic monthly budget and reservation tracker backed by SQLite."""

    def __init__(
        self,
        monthly_budget_inr=DEFAULT_MONTHLY_BUDGET_INR,
        db_path=DEFAULT_DB_PATH,
        today_provider=date.today,
    ):
        self.monthly_budget_paise = _to_paise(
            monthly_budget_inr, "monthly_budget_inr"
        )
        self.db_path = str(db_path)
        self.today_provider = today_provider
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _month(self):
        return self.today_provider().strftime("%Y-%m")

    def _connect(self):
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self):
        with self._connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS ai_budget_months (
                    month TEXT PRIMARY KEY,
                    budget_paise INTEGER NOT NULL CHECK (budget_paise >= 0),
                    spent_paise INTEGER NOT NULL DEFAULT 0 CHECK (spent_paise >= 0),
                    reserved_paise INTEGER NOT NULL DEFAULT 0 CHECK (reserved_paise >= 0)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS ai_budget_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    month TEXT NOT NULL,
                    reserved_paise INTEGER NOT NULL CHECK (reserved_paise >= 0),
                    actual_paise INTEGER,
                    status TEXT NOT NULL CHECK (status IN ('RESERVED', 'SETTLED', 'RELEASED')),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    settled_at TEXT
                )
            """)
            connection.execute("""
                INSERT OR IGNORE INTO ai_budget_months (month, budget_paise)
                VALUES (?, ?)
            """, (self._month(), self.monthly_budget_paise))

    def snapshot(self):
        month = self._month()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                INSERT OR IGNORE INTO ai_budget_months (month, budget_paise)
                VALUES (?, ?)
            """, (month, self.monthly_budget_paise))
            row = connection.execute(
                "SELECT * FROM ai_budget_months WHERE month = ?", (month,)
            ).fetchone()
        budget = row["budget_paise"]
        spent = row["spent_paise"]
        reserved = row["reserved_paise"]
        return {
            "month": month,
            "monthly_budget_inr": budget / 100,
            "spent_inr": spent / 100,
            "reserved_inr": reserved / 100,
            "remaining_inr": max(0, budget - spent - reserved) / 100,
            "available": spent + reserved < budget,
        }

    def reserve(self, estimated_cost_inr):
        estimate = _to_paise(estimated_cost_inr, "estimated_cost_inr")
        month = self._month()
        reservation_id = str(uuid4())
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                INSERT OR IGNORE INTO ai_budget_months (month, budget_paise)
                VALUES (?, ?)
            """, (month, self.monthly_budget_paise))
            row = connection.execute(
                "SELECT * FROM ai_budget_months WHERE month = ?", (month,)
            ).fetchone()
            if row["spent_paise"] + row["reserved_paise"] + estimate > row["budget_paise"]:
                raise AIBudgetExceededError(
                    "AI monthly budget would be exceeded; provider request blocked."
                )
            connection.execute("""
                INSERT INTO ai_budget_reservations
                (reservation_id, month, reserved_paise, status)
                VALUES (?, ?, ?, 'RESERVED')
            """, (reservation_id, month, estimate))
            connection.execute("""
                UPDATE ai_budget_months SET reserved_paise = reserved_paise + ?
                WHERE month = ?
            """, (estimate, month))
        return reservation_id

    def settle(self, reservation_id, actual_cost_inr):
        actual = _to_paise(actual_cost_inr, "actual_cost_inr")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            reservation = connection.execute("""
                SELECT * FROM ai_budget_reservations WHERE reservation_id = ?
            """, (reservation_id,)).fetchone()
            if reservation is None or reservation["status"] != "RESERVED":
                raise ValueError("Unknown or inactive AI budget reservation.")
            connection.execute("""
                UPDATE ai_budget_months
                SET reserved_paise = reserved_paise - ?, spent_paise = spent_paise + ?
                WHERE month = ?
            """, (
                reservation["reserved_paise"], actual, reservation["month"]
            ))
            connection.execute("""
                UPDATE ai_budget_reservations
                SET actual_paise = ?, status = 'SETTLED',
                    settled_at = CURRENT_TIMESTAMP
                WHERE reservation_id = ?
            """, (actual, reservation_id))
        return self.snapshot()

    def release(self, reservation_id):
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            reservation = connection.execute("""
                SELECT * FROM ai_budget_reservations WHERE reservation_id = ?
            """, (reservation_id,)).fetchone()
            if reservation is None or reservation["status"] != "RESERVED":
                raise ValueError("Unknown or inactive AI budget reservation.")
            connection.execute("""
                UPDATE ai_budget_months
                SET reserved_paise = reserved_paise - ?
                WHERE month = ?
            """, (reservation["reserved_paise"], reservation["month"]))
            connection.execute("""
                UPDATE ai_budget_reservations
                SET status = 'RELEASED', settled_at = CURRENT_TIMESTAMP
                WHERE reservation_id = ?
            """, (reservation_id,))
        return self.snapshot()
