
"""Central configuration for WealthPilot."""

from dataclasses import dataclass
import os
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    project_name: str = "WealthPilot"
    app_env: str = os.getenv("APP_ENV", "development")

    initial_capital_inr: float = float(
        os.getenv("INITIAL_CAPITAL_INR", "50000")
    )

    trading_mode: str = "PAPER"
    # Entry authorization mode; intentionally independent of the PAPER/LIVE view.
    operating_mode: str = os.getenv("OPERATING_MODE", "MANUAL").strip().upper()
    live_trading_enabled: bool = False
    require_order_approval: bool = True

    # AI research is disabled until a provider adapter is explicitly configured.
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    ai_enabled: bool = os.getenv("AI_ENABLED", "false").strip().lower() == "true"
    # One shared operating cap across AI, market data, hosting and misc.
    project_monthly_budget_inr: float = float(
        os.getenv("PROJECT_MONTHLY_BUDGET_INR", "3000")
    )
    ai_monthly_budget_inr: float = float(
        os.getenv("AI_MONTHLY_BUDGET_INR", "1000")
    )

    risk_per_trade: float = 0.005
    max_daily_loss: float = 0.01

    default_period: str = "6mo"
    default_interval: str = "1d"


settings = Settings()

if settings.operating_mode not in {"MANUAL", "SEMI_AUTOMATED", "FULLY_AUTOMATED"}:
    raise ValueError("OPERATING_MODE must be MANUAL, SEMI_AUTOMATED or FULLY_AUTOMATED.")

if settings.trading_mode != "PAPER":
    raise RuntimeError("Only PAPER mode is supported currently.")

if settings.live_trading_enabled:
    raise RuntimeError("Live trading is disabled in this version.")

if settings.initial_capital_inr <= 0:
    raise ValueError("Initial capital must be positive.")

if settings.project_monthly_budget_inr <= 0:
    raise ValueError("Project monthly budget must be positive.")

if settings.ai_monthly_budget_inr < 0:
    raise ValueError("AI monthly budget cannot be negative.")

if settings.ai_monthly_budget_inr > settings.project_monthly_budget_inr:
    raise ValueError("AI category budget cannot exceed the global project budget.")
