# WealthPilot Data Quality - Phase 2

Adds data/quality.py and offline tests.

Checks:
- Duplicate timestamps
- Unsorted candles
- Missing candles against a supplied exchange-session schedule
- Stale data when now and max_staleness are supplied
- Timezone normalization to UTC

Naive timestamps are interpreted in the declared exchange timezone:
Asia/Kolkata for Indian markets or America/New_York for US markets.

Missing-candle detection is deliberately schedule-driven. Weekends, holidays
and closed sessions must not be mistaken for missing data.

This module assesses data only. It does not fetch market data or place orders.
