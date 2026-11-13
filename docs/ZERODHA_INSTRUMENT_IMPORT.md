# Zerodha Instrument-Master Import and Refresh

## Supported snapshot scopes

The importer follows the Kite instrument dump's separate `exchange`,
`segment` and `instrument_type` fields.

| Exchange | Kite segment | Kite instrument_type | WealthPilot segment |
|---|---|---|---|
| NSE | NSE | EQ | CASH |
| NFO | NFO-FUT | FUT | INDEX_FUTURES or STOCK_FUTURES |
| NFO | NFO-OPT | CE | INDEX_OPTIONS or STOCK_OPTIONS |
| NFO | NFO-OPT | PE | INDEX_OPTIONS or STOCK_OPTIONS |

Index-vs-stock derivative classification uses the underlying `name` when
populated. The initial index-underlying allow-list is explicit in the importer
and must be reviewed when new index contracts are introduced.

The refresh workflow currently supports two complete exchange scopes:
- `NSE`: NSE cash-equity rows.
- `NFO`: NFO futures and options rows (`NFO-FUT`, `NFO-OPT`).

MCX, BSE/BFO, CDS and other product families are not silently treated as
supported. They are not part of the NSE/NFO deactivation scopes.

## One-time import vs. refresh

`import_rows()` and `fetch_and_import()` are insert-only operations. They
reject duplicate contracts already in the store.

`refresh_rows()` and `fetch_and_refresh()` reconcile a complete exchange
snapshot. Reconciliation is atomic and produces an audit record.

For each contract in the declared scope:
- New canonical contracts are inserted.
- Existing canonical contracts are updated with current provider token,
  symbol and contract specifications while preserving the original internal
  `instrument_id` and creation timestamp.
- Unchanged contracts are left untouched.
- Previously active contracts missing from the complete snapshot are marked
  inactive; records are not physically deleted.
- Other exchanges and segments outside the declared scope are untouched.

Safety checks:
- Empty snapshots are rejected; they cannot deactivate a catalogue.
- Any unsupported row inside the requested exchange/segment scope aborts the
  refresh, because treating an unknown row as absent could deactivate a valid
  contract.
- Malformed supported rows abort the refresh before database changes.
- Duplicate canonical contracts or IDs abort the refresh.
- All updates, inserts, deactivations and the refresh audit record commit in a
  single SQLite transaction.
- A failed transaction leaves the prior catalogue and audit history unchanged.

A successful refresh audit record includes source, scope, received/imported/
skipped counts, inserted/updated/unchanged/deactivated counts and completion
time. The store exposes recent records through `list_refresh_runs()`.

## Usage

After a valid Zerodha login session exists, application code can call:

```python
from brokers.zerodha.client import get_authenticated_client
from instruments import InstrumentStore
from instruments.importers import ZerodhaInstrumentImporter

kite = get_authenticated_client()
store = InstrumentStore()

# First import or a later safe exchange-scoped refresh:
report = ZerodhaInstrumentImporter.fetch_and_refresh(
    kite, store, exchange="NSE"
)
print(report)
print(store.list_refresh_runs())
```

For NFO futures and options, pass `exchange="NFO"`. Do not run a refresh for
an exchange until its full snapshot scope is supported and validated.

This is a callable workflow, not yet an automatically scheduled background
job. The broker-supplied exchange dump should be fetched as a complete
snapshot; partial files or manually filtered lists must never be passed to
reconciliation.

## Safety boundary

Importing or refreshing instrument metadata does not enable scanning, paper
orders or live orders. A contract is paper-trading ready only after market
data, calendar, contract specifications, fees, margin/payoff, risk controls
and simulator behaviour are separately validated. Live trading remains
disabled.
