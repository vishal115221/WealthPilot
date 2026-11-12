"""WealthPilot command-line health check."""
from config.settings import settings


def main() -> None:
    print("=" * 48)
    print(f"{settings.project_name} — research environment")
    print("=" * 48)
    print(f"Environment: {settings.app_env}")
    print(f"Trading mode: {settings.trading_mode}")
    print(f"Live trading enabled: {settings.live_trading_enabled}")
    print(f"Order approval required: {settings.require_order_approval}")
    print(f"Research capital: ₹{settings.initial_capital_inr:,.2f}")
    print("Status: configuration loaded successfully")
    print("Note: no broker orders can be placed by this starter.")
    print("=" * 48)


if __name__ == "__main__":
    main()
