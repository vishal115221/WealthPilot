# WealthPilot Market Data Engine - Phase 1

This phase adds a provider-independent historical market-data interface.

New modules:
- data/providers/base.py: provider contract and candle validation
- data/providers/yahoo.py: adapter using existing fetch_history()
- data/market_data_service.py: common service entry point
- tests/test_market_data_engine.py: offline tests

Example:

from data.market_data_service import get_historical_candles
from data.providers.yahoo import YahooFinanceProvider

candles = get_historical_candles(
    YahooFinanceProvider(),
    "RELIANCE.NS",
    period="6mo",
    interval="1d"
)

Yahoo Finance is for historical research and prototyping, not live execution.
No broker orders are placed by this module.
