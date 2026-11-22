"""Market-data provider interfaces and implementations."""
from data.providers.base import MarketDataProvider
from data.providers.zerodha_provider import ZerodhaMarketDataProvider

__all__ = ["MarketDataProvider", "ZerodhaMarketDataProvider"]
