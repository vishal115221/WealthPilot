# WealthPilot market news collector

This is an opt-in, research-only RSS/Atom collector. It does not crawl arbitrary
web pages, verify facts, infer market reaction, create trade signals, approve
proposals, or execute orders.

## Configure feeds

Set `WEALTHPILOT_NEWS_FEEDS` to a semicolon-separated list of RSS/Atom HTTP(S)
feed URLs from sources you have reviewed. Prefer official exchange/company/
regulator announcements and reputable financial publishers. Feed terms and
availability are controlled by each publisher; verify that automated retrieval
is permitted before adding a feed.

The NSE cash Zerodha instrument-master importer also stores the broker-provided
issuer name field. The worker automatically reads active NSE cash issuer names
from data/instruments.db on every collection cycle and combines them with any
explicit aliases configured below. Refresh the NSE instrument master to update
this mapping. This is exact issuer-name matching, not fuzzy inference.

Set WEALTHPILOT_NEWS_SYMBOL_ALIASES to a JSON object for additional exact
aliases you have independently reviewed. Example:

```json
{"RELIANCE":["Reliance Industries"],"TCS":["Tata Consultancy Services"]}
```

Only exact token/alias matches are attached to stocks. No fuzzy entity inference
is performed. Headlines without a publication timestamp are stored but excluded
from fresh-event context. Duplicate canonical URLs are stored once.

## Run once

```powershell
# Optional: override the built-in NSE/BSE/SEBI/RBI baseline feeds
$env:WEALTHPILOT_NEWS_FEEDS = "https://publisher.example/rss"
$env:WEALTHPILOT_NEWS_SYMBOL_ALIASES = '{"RELIANCE":["Reliance Industries"]}'
python -m news_intelligence.worker --enable --once
```

## Supervise with other workers

Add `news` to the existing explicit worker list and configure a 5-minute
collection interval:

```powershell
python -m paper_trading.worker_supervisor --enable --workers monitor,cash,fno,news --monitor-interval 15 --cash-interval 300 --fno-interval 300 --news-interval 300
```

The worker writes to `data/market_news.sqlite3`. The existing supervisor status
file reports the news worker process state. The worker is local: collection
stops when the computer is off, asleep, disconnected, or the process is stopped.
A genuinely continuous service requires deployment to an always-on host.

## Evidence semantics

All ingested items are labelled UNVERIFIED_FEED; sentiment/impact and event
category are deterministic headline-based classifications, not AI fact-checks.
Categories include financial distress, legal/litigation, regulatory, market
operations, macro policy, sector development, corporate actions, earnings,
contracts/orders and management. `market_reaction_status` remains
`NOT_ASSESSED`. The AI Assistant receives only fresh, exact-symbol matches and
is instructed to treat them as unverified context. Independent verification,
priced-in analysis, broader entity resolution, official-source adapters, and
user-facing news alerts remain follow-on work.
