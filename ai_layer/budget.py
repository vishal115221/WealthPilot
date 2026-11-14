"""SQLite-backed global monthly operating budget for WealthPilot.

All categories share one hard project cap. Category caps are sub-limits and
cannot exceed the global cap. Amounts are stored in paise.
"""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import sqlite3
from uuid import uuid4


DEFAULT_PROJECT_BUDGET_INR = Decimal("3000.00")
DEFAULT_CATEGORY_BUDGETS_INR = {
    "AI": Decimal("1000.00"),
    "MARKET_DATA": Decimal("1000.00"),
    "HOSTING": Decimal("500.00"),
    "MISC": Decimal("500.00"),
}
DEFAULT_DB_PATH = Path("data") / "project_usage.db"
CATEGORIES = frozenset(DEFAULT_CATEGORY_BUDGETS_INR)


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


class ProjectBudgetExceededError(RuntimeError):
    """Raised when a reservation or expense exceeds a project/category cap."""


class ProjectBudget:
    """Atomic shared budget for AI, data, hosting and miscellaneous expenses."""

    def __init__(
        self,
        monthly_budget_inr=DEFAULT_PROJECT_BUDGET_INR,
        category_budgets_inr=None,
        db_path=DEFAULT_DB_PATH,
        today_provider=date.today,
    ):
        self.monthly_budget_paise = _to_paise(
            monthly_budget_inr, "monthly_budget_inr"
        )
        configured = category_budgets_inr or DEFAULT_CATEGORY_BUDGETS_INR
        self.category_budgets_paise = {
            str(category).strip().upper(): _to_paise(
                amount, f"{category}_budget_inr"
            )
            for category, amount in configured.items()
        }
        if not self.category_budgets_paise:
            raise ValueError("At least one project budget category is required.")
        if set(self.category_budgets_paise) - CATEGORIES:
            raise ValueError("Unsupported project budget category.")
        if sum(self.category_budgets_paise.values()) > self.monthly_budget_paise:
            raise ValueError("Category budgets cannot exceed the global project cap.")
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
                CREATE TABLE IF NOT EXISTS project_budget_months (
                    month TEXT PRIMARY KEY,
                    budget_paise INTEGER NOT NULL CHECK (budget_paise >= 0),
                    spent_paise INTEGER NOT NULL DEFAULT 0 CHECK (spent_paise >= 0),
                    reserved_paise INTEGER NOT NULL DEFAULT 0 CHECK (reserved_paise >= 0)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS project_budget_categories (
                    month TEXT NOT NULL,
                    category TEXT NOT NULL,
                    budget_paise INTEGER NOT NULL CHECK (budget_paise >= 0),
                    spent_paise INTEGER NOT NULL DEFAULT 0 CHECK (spent_paise >= 0),
                    reserved_paise INTEGER NOT NULL DEFAULT 0 CHECK (reserved_paise >= 0),
                    PRIMARY KEY (month, category)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS project_budget_entries (
                    entry_id TEXT PRIMARY KEY,
                    month TEXT NOT NULL,
                    category TEXT NOT NULL,
                    amount_paise INTEGER NOT NULL CHECK (amount_paise >= 0),
                    description TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS project_budget_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    month TEXT NOT NULL,
                    category TEXT NOT NULL,
                    reserved_paise INTEGER NOT NULL CHECK (reserved_paise >= 0),
                    actual_paise INTEGER,
                    status TEXT NOT NULL CHECK (status IN ('RESERVED', 'SETTLED', 'RELEASED')),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    settled_at TEXT
                )
            """)
            self._ensure_month(connection, self._month())

    def _ensure_month(self, connection, month):
        connection.execute("""
            INSERT OR IGNORE INTO project_budget_months (month, budget_paise)
            VALUES (?, ?)
        """, (month, self.monthly_budget_paise))
        for category, cap in self.category_budgets_paise.items():
            connection.execute("""
                INSERT OR IGNORE INTO project_budget_categories
                (month, category, budget_paise) VALUES (?, ?, ?)
            """, (month, category, cap))

    def _snapshot_in(self, connection, month):
        project = connection.execute(
            "SELECT * FROM project_budget_months WHERE month = ?", (month,)
        ).fetchone()
        categories = connection.execute("""
            SELECT * FROM project_budget_categories
            WHERE month = ? ORDER BY category
        """, (month,)).fetchall()
        budget = project["budget_paise"]
        spent = project["spent_paise"]
        reserved = project["reserved_paise"]
        return {
            "month": month,
            "monthly_budget_inr": budget / 100,
            "spent_inr": spent / 100,
            "reserved_inr": reserved / 100,
            "remaining_inr": max(0, budget - spent - reserved) / 100,
            "available": spent + reserved < budget,
            "categories": {
                row["category"]: {
                    "monthly_budget_inr": row["budget_paise"] / 100,
                    "spent_inr": row["spent_paise"] / 100,
                    "reserved_inr": row["reserved_paise"] / 100,
                    "remaining_inr": max(
                        0, row["budget_paise"] - row["spent_paise"]
                        - row["reserved_paise"]
                    ) / 100,
                }
                for row in categories
            },
        }

    def snapshot(self):
        month = self._month()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._ensure_month(connection, month)
            return self._snapshot_in(connection, month)

    def reserve(self, category, estimated_cost_inr):
        category = str(category).strip().upper()
        if category not in self.category_budgets_paise:
            raise ValueError("Unknown project budget category.")
        estimate = _to_paise(estimated_cost_inr, "estimated_cost_inr")
        month = self._month()
        reservation_id = str(uuid4())
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._ensure_month(connection, month)
            project = connection.execute(
                "SELECT * FROM project_budget_months WHERE month = ?", (month,)
            ).fetchone()
            bucket = connection.execute("""
                SELECT * FROM project_budget_categories
                WHERE month = ? AND category = ?
            """, (month, category)).fetchone()
            if (project["spent_paise"] + project["reserved_paise"] + estimate
                    > project["budget_paise"]):
                raise ProjectBudgetExceededError(
                    "Global monthly project budget would be exceeded; expense blocked."
                )
            if (bucket["spent_paise"] + bucket["reserved_paise"] + estimate
                    > bucket["budget_paise"]):
                raise ProjectBudgetExceededError(
                    f"{category} category budget would be exceeded; expense blocked."
                )
            connection.execute("""
                INSERT INTO project_budget_reservations
                (reservation_id, month, category, reserved_paise, status)
                VALUES (?, ?, ?, ?, 'RESERVED')
            """, (reservation_id, month, category, estimate))
            connection.execute("""
                UPDATE project_budget_months
                SET reserved_paise = reserved_paise + ? WHERE month = ?
            """, (estimate, month))
            connection.execute("""
                UPDATE project_budget_categories
                SET reserved_paise = reserved_paise + ?
                WHERE month = ? AND category = ?
            """, (estimate, month, category))
        return reservation_id

    def settle(self, reservation_id, actual_cost_inr):
        actual = _to_paise(actual_cost_inr, "actual_cost_inr")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            reservation = connection.execute("""
                SELECT * FROM project_budget_reservations WHERE reservation_id = ?
            """, (reservation_id,)).fetchone()
            if reservation is None or reservation["status"] != "RESERVED":
                raise ValueError("Unknown or inactive project budget reservation.")
            month, category = reservation["month"], reservation["category"]
            project = connection.execute(
                "SELECT * FROM project_budget_months WHERE month = ?", (month,)
            ).fetchone()
            bucket = connection.execute("""
                SELECT * FROM project_budget_categories
                WHERE month = ? AND category = ?
            """, (month, category)).fetchone()
            # A provider's actual charge may exceed its estimate. Record it,
            # but block future reservations once either cap is exhausted.
            connection.execute("""
                UPDATE project_budget_months
                SET reserved_paise = reserved_paise - ?, spent_paise = spent_paise + ?
                WHERE month = ?
            """, (reservation["reserved_paise"], actual, month))
            connection.execute("""
                UPDATE project_budget_categories
                SET reserved_paise = reserved_paise - ?, spent_paise = spent_paise + ?
                WHERE month = ? AND category = ?
            """, (reservation["reserved_paise"], actual, month, category))
            connection.execute("""
                UPDATE project_budget_reservations
                SET actual_paise = ?, status = 'SETTLED',
                    settled_at = CURRENT_TIMESTAMP WHERE reservation_id = ?
            """, (actual, reservation_id))
            snapshot = self._snapshot_in(connection, self._month())
        return snapshot

    def release(self, reservation_id):
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            reservation = connection.execute("""
                SELECT * FROM project_budget_reservations WHERE reservation_id = ?
            """, (reservation_id,)).fetchone()
            if reservation is None or reservation["status"] != "RESERVED":
                raise ValueError("Unknown or inactive project budget reservation.")
            connection.execute("""
                UPDATE project_budget_months
                SET reserved_paise = reserved_paise - ? WHERE month = ?
            """, (reservation["reserved_paise"], reservation["month"]))
            connection.execute("""
                UPDATE project_budget_categories
                SET reserved_paise = reserved_paise - ?
                WHERE month = ? AND category = ?
            """, (reservation["reserved_paise"], reservation["month"],
                  reservation["category"]))
            connection.execute("""
                UPDATE project_budget_reservations
                SET status = 'RELEASED', settled_at = CURRENT_TIMESTAMP
                WHERE reservation_id = ?
            """, (reservation_id,))
            return self._snapshot_in(connection, self._month())

    def record_expense(self, category, amount_inr, description):
        """Record a non-reserved expense, enforcing both global and category caps."""
        category = str(category).strip().upper()
        if category not in self.category_budgets_paise:
            raise ValueError("Unknown project budget category.")
        amount = _to_paise(amount_inr, "amount_inr")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("description must be a non-empty string.")
        month = self._month()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._ensure_month(connection, month)
            project = connection.execute(
                "SELECT * FROM project_budget_months WHERE month = ?", (month,)
            ).fetchone()
            bucket = connection.execute("""
                SELECT * FROM project_budget_categories
                WHERE month = ? AND category = ?
            """, (month, category)).fetchone()
            if project["spent_paise"] + project["reserved_paise"] + amount > project["budget_paise"]:
                raise ProjectBudgetExceededError("Global monthly project budget would be exceeded.")
            if bucket["spent_paise"] + bucket["reserved_paise"] + amount > bucket["budget_paise"]:
                raise ProjectBudgetExceededError(f"{category} category budget would be exceeded.")
            connection.execute("""
                UPDATE project_budget_months SET spent_paise = spent_paise + ?
                WHERE month = ?
            """, (amount, month))
            connection.execute("""
                UPDATE project_budget_categories SET spent_paise = spent_paise + ?
                WHERE month = ? AND category = ?
            """, (amount, month, category))
            connection.execute("""
                INSERT INTO project_budget_entries
                (entry_id, month, category, amount_paise, description)
                VALUES (?, ?, ?, ?, ?)
            """, (str(uuid4()), month, category, amount, description.strip()))
            return self._snapshot_in(connection, month)


class AIBudget(ProjectBudget):
    """Compatibility facade for AI-only callers using the shared project cap.

    The AI cap is a category sub-limit; all categories still share the same
    global project budget database and monthly ceiling.
    """

    def __init__(self, monthly_budget_inr=DEFAULT_PROJECT_BUDGET_INR,
                 db_path=DEFAULT_DB_PATH, today_provider=date.today,
                 project_monthly_budget_inr=DEFAULT_PROJECT_BUDGET_INR,
                 category_budgets_inr=None):
        categories = category_budgets_inr or DEFAULT_CATEGORY_BUDGETS_INR
        if monthly_budget_inr != DEFAULT_PROJECT_BUDGET_INR:
            categories = dict(categories)
            categories["AI"] = monthly_budget_inr
        super().__init__(
            monthly_budget_inr=project_monthly_budget_inr,
            category_budgets_inr=categories,
            db_path=db_path,
            today_provider=today_provider,
        )

    def reserve(self, estimated_cost_inr):
        return super().reserve("AI", estimated_cost_inr)
