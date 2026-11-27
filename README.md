# WealthPilot
Personal AI-powered trading and investment research system


## Paper worker operations

All background workers are opt-in. The monitor, NSE cash scanner and F&O scanner
create or update Paper records only. Cash and F&O scanners create PENDING proposals
and never approve or execute them. Live broker execution remains disabled.

### Start supervised workers (Windows PowerShell)

```powershell
python -m paper_trading.worker_supervisor --enable --workers monitor,fno,cash
```

The supervisor starts the monitor every 30 seconds and both cash and F&O
research workers every 300 seconds. Cash proposals require SEMI_AUTOMATED mode,
a current Paper daily P&L snapshot, and a refreshed NSE cash instrument master. It restarts a child after an unexpected exit using capped
exponential backoff (2, 4, 8, ... up to 60 seconds). Each worker retains its own
single-instance lock. The supervisor also takes a separate lock.

Use `Ctrl+C` to stop the supervisor and its child processes gracefully.

### Status and diagnostics

The supervisor writes `data/worker_supervisor_status.json` atomically. It
reports whether the supervisor is running, each worker PID/state, restart
counts, and the next restart delay. This is a local process-health snapshot,
not a broker-connectivity or market-data health guarantee.

Run the offline monitor check independently:

```powershell
python -m paper_trading.monitor_worker --self-test
```

### Important deployment limits

- The supervisor only restarts processes while the supervisor itself is alive.
  It does not survive Windows shutdown, power loss, or laptop sleep.
- To restart after Windows reboot, configure Windows Task Scheduler to launch
  the supervisor at user logon or system startup. The machine must be powered on.
- To operate while the laptop is off, deploy on an always-on host with secured
  credentials, persistent encrypted storage, monitoring, backups, and an
  explicit operational runbook.
- Do not run the monitor or F&O workers separately when the supervisor already
  manages them; their process locks will reject duplicate instances.
- This supervisor does not recover database corruption, stale capital
  reservations, or orphan proposals. Those require a separate reconciliation
  process and must be verified before enabling unattended scanning.


### Reconcile Paper proposal capital reservations

Cash and F&O approval inboxes are stored separately from the shared Paper ledger.
A hard process stop between proposal creation and capital reservation can leave
an unreserved proposal; a stop after a proposal becomes terminal can leave a
stale reservation. Run the reconciliation command after an unclean shutdown or
as part of operational checks:

```powershell
# Inspect inconsistencies without changing data
python -m paper_trading.reservation_reconciliation --dry-run

# Apply conservative repairs
python -m paper_trading.reservation_reconciliation
```

The repair mode rejects PENDING/APPROVED proposals with no ACTIVE reservation,
releases ACTIVE reservations whose proposal is missing or REJECTED/EXPIRED, and
marks an ACTIVE reservation CONSUMED when its proposal is already EXECUTED.
An EXECUTING proposal without an ACTIVE reservation is reported for manual
recovery and is never automatically reset or released. The command never places
broker orders. Back up the SQLite databases before manual repair operations.
