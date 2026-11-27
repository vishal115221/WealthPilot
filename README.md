# WealthPilot
Personal AI-powered trading and investment research system


## Paper worker operations

All background workers are opt-in. The monitor and F&O scanner create or update
Paper records only; the F&O worker creates PENDING proposals and never approves
or executes them. Live broker execution remains disabled.

### Start supervised workers (Windows PowerShell)

```powershell
python -m paper_trading.worker_supervisor --enable --workers monitor,fno
```

The supervisor starts the monitor every 30 seconds and the F&O research worker
every 300 seconds. It restarts a child after an unexpected exit using capped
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
