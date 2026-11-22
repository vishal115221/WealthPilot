"""Construct the shared budget-gated AI research service from app settings."""
from ai_layer.budget import ProjectBudget
from ai_layer.hybrid_provider import HybridProvider
from ai_layer.service import AIResearchService
from config.settings import settings


def build_ai_research_service(*, capability_db_path=None, enabled_override=None):
    """Build Gemini-primary/Ollama-fallback research service.

    AI remains disabled unless AI_ENABLED=true is explicitly set in .env or an
    explicit enabled_override is supplied by a trusted caller.
    """
    global_cap = float(settings.project_monthly_budget_inr)
    ai_cap = min(float(settings.ai_monthly_budget_inr), global_cap)
    remainder = max(0.0, global_cap - ai_cap)
    market_data_cap = min(1000.0, remainder)
    remainder -= market_data_cap
    hosting_cap = min(500.0, remainder)
    remainder -= hosting_cap
    category_budgets = {
        "AI": ai_cap,
        "MARKET_DATA": market_data_cap,
        "HOSTING": hosting_cap,
        "MISC": remainder,
    }
    budget = ProjectBudget(
        monthly_budget_inr=global_cap,
        category_budgets_inr=category_budgets,
    )
    enabled = settings.ai_enabled if enabled_override is None else bool(enabled_override)
    capability_kwargs = (
        {} if capability_db_path is None
        else {"capability_db_path": capability_db_path}
    )
    return AIResearchService(
        budget,
        provider=HybridProvider(),
        enabled=enabled,
        max_output_tokens=600,
        **capability_kwargs,
    )
