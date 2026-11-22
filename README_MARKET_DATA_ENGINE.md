# WealthPilot Market Data Engine

## Primary data provider

Zerodha Kite Connect is the primary market-data provider for Indian
market instruments.

Historical candles are fetched through the shared market-data facade:

```python
from data.market_data import fetch_history

candles = fetch_history(
    "RELIANCE",
    period="6mo",
    interval="1d",
)
```

## Data-source policy

- Zerodha Kite is the default provider for NSE market data.
- Yahoo Finance is not an automatic fallback.
- If Zerodha authentication or data retrieval fails, the application
  must report the failure instead of silently switching providers.
- Historical candles must not be presented as live prices.
- Quote snapshots and historical candles must be clearly distinguished.
- US-market data is not provided by Zerodha and must be reported as
  unavailable until a separate provider is explicitly configured
  and validated.

No broker orders are placed by the market-data module.
