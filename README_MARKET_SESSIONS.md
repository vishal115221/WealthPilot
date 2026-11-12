# WealthPilot Market Sessions - Phase 3

This phase generates session-aware expected timestamps.

US equities:
- Pre-market: 04:00-09:30 America/New_York
- Regular: 09:30-16:00 America/New_York
- After-hours: 16:00-20:00 America/New_York

NSE cash:
- Pre-open auction event marker: 09:00 Asia/Kolkata
- Regular continuous session: 09:15-15:30 Asia/Kolkata
- Closing auction event marker: 15:40 Asia/Kolkata

US pre-market, regular and post-market sessions generate continuous candles.
NSE auction windows generate event markers, not synthetic OHLC candles.
Daily candles are generated for regular sessions only.

The schedule uses IANA timezones and handles US daylight saving transitions.
Caller-supplied holidays are supported, but this is not an official exchange
calendar. Special sessions, exchange notices, halts, broker permissions and
data-provider availability must be handled separately.

No market data is fetched and no broker orders are placed.
