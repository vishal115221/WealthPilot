# Session-aware data quality integration

Connects market_sessions.py with quality.py.

Features:
- Excludes future and incomplete intraday candles.
- Checks expected candles only during market sessions.
- Excludes auction events from OHLC candle checks.
- Uses NSE 15:30 IST and US 16:00 Eastern regular close
  for daily candle completion.
- Accepts caller-supplied holidays.
- US extended sessions are excluded by default.

Assumptions:
- Intraday timestamps represent candle START times.
- Daily timestamps represent the local trading date or session start.
- Holidays must be supplied by the caller.

This module does not fetch data or place orders.
