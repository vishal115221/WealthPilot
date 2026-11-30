"""Opt-in supervisor for WealthPilot's Paper-only background workers.

The supervisor restarts a worker process after an unexpected exit. It does not
change trading modes, approve proposals, or place broker orders.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from paper_trading.monitor_worker import _ProcessLock

WORKER_MODULES = {
    "monitor": "paper_trading.monitor_worker",
    "fno": "scanner.fno_worker",
    "cash": "scanner.cash_worker",
    "news": "news_intelligence.worker",
    "instruments": "instruments.refresh_worker",
}


def worker_command(name: str, *, interval_seconds: int) -> list[str]:
    """Build an explicit opt-in command for one supported worker."""
    if name not in WORKER_MODULES:
        raise ValueError(f"Unsupported worker: {name}")
    minimum, maximum = (
        (10, 300) if name == "monitor"
        else (3600, 86400) if name == "instruments"
        else (60, 3600) if name == "news"
        else (60, 1800)
    )
    if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int):
        raise ValueError("Worker interval must be an integer.")
    if not minimum <= interval_seconds <= maximum:
        raise ValueError(f"{name} interval must be between {minimum} and {maximum} seconds.")
    return [
        sys.executable, "-m", WORKER_MODULES[name],
        "--enable", "--interval", str(interval_seconds),
    ]


def restart_delay_seconds(restart_count: int, *, initial: int = 2, maximum: int = 60) -> int:
    """Return capped exponential backoff; first restart waits initial seconds."""
    if isinstance(restart_count, bool) or not isinstance(restart_count, int) or restart_count < 1:
        raise ValueError("restart_count must be a positive integer.")
    if initial < 1 or maximum < initial:
        raise ValueError("Invalid restart backoff bounds.")
    return min(maximum, initial * (2 ** min(restart_count - 1, 20)))


def _write_status(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def run_supervisor(
    *, workers: tuple[str, ...], monitor_interval_seconds: int = 30,
    fno_interval_seconds: int = 300, cash_interval_seconds: int = 300,
    news_interval_seconds: int = 300, instrument_interval_seconds: int = 21600,
    status_file: str | Path = "data/worker_supervisor_status.json",
    initial_restart_delay: int = 2, max_restart_delay: int = 60,
    poll_seconds: float = 1.0,
) -> None:
    """Run selected workers and restart them until shutdown is requested."""
    if not workers or len(set(workers)) != len(workers):
        raise ValueError("Select one or more unique workers.")
    for name in workers:
        if name not in WORKER_MODULES:
            raise ValueError(f"Unsupported worker: {name}")
    if isinstance(poll_seconds, bool) or not isinstance(poll_seconds, (int, float)) or poll_seconds <= 0:
        raise ValueError("poll_seconds must be a positive number.")
    # Validate every startup setting before acquiring the lock or launching children.
    for name in workers:
        interval = (
            monitor_interval_seconds if name == "monitor"
            else cash_interval_seconds if name == "cash"
            else news_interval_seconds if name == "news"
            else instrument_interval_seconds if name == "instruments"
            else fno_interval_seconds
        )
        worker_command(name, interval_seconds=interval)
    restart_delay_seconds(1, initial=initial_restart_delay, maximum=max_restart_delay)

    status_path = Path(status_file)
    lock_path = status_path.with_suffix(status_path.suffix + ".lock")
    children: dict[str, subprocess.Popen] = {}
    restart_counts = {name: 0 for name in workers}
    last_exit_codes = {name: None for name in workers}
    last_errors = {name: None for name in workers}
    next_start = {name: 0.0 for name in workers}
    stopping = False
    previous_handlers = {}

    def request_stop(signum, frame):
        nonlocal stopping
        stopping = True

    with _ProcessLock(lock_path):
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                previous_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, request_stop)
            except (ValueError, OSError):
                # Signal handlers can only be installed from the main thread.
                pass
        try:
            while not stopping:
                now = time.monotonic()
                for name in workers:
                    child = children.get(name)
                    if child is not None and child.poll() is not None:
                        exit_code = child.returncode
                        children.pop(name, None)
                        last_exit_codes[name] = exit_code
                        last_errors[name] = f"Worker exited unexpectedly with code {exit_code}."
                        restart_counts[name] += 1
                        delay = restart_delay_seconds(
                            restart_counts[name],
                            initial=initial_restart_delay,
                            maximum=max_restart_delay,
                        )
                        next_start[name] = now + delay
                        print(
                            f"[supervisor] {name} exited ({exit_code}); "
                            f"restart {restart_counts[name]} in {delay}s",
                            flush=True,
                        )
                    if name not in children and now >= next_start[name] and not stopping:
                        interval = (
                            monitor_interval_seconds if name == "monitor"
                            else cash_interval_seconds if name == "cash"
                            else news_interval_seconds if name == "news"
                            else instrument_interval_seconds if name == "instruments"
                            else fno_interval_seconds
                        )
                        command = worker_command(name, interval_seconds=interval)
                        try:
                            children[name] = subprocess.Popen(command)
                            last_errors[name] = None
                            print(f"[supervisor] started {name} pid={children[name].pid}", flush=True)
                        except OSError as exc:
                            restart_counts[name] += 1
                            delay = restart_delay_seconds(
                                restart_counts[name],
                                initial=initial_restart_delay,
                                maximum=max_restart_delay,
                            )
                            next_start[name] = now + delay
                            last_errors[name] = f"Worker launch failed: {type(exc).__name__}: {exc}"
                            print(
                                f"[supervisor] could not start {name}: {last_errors[name]}; "
                                f"retry {restart_counts[name]} in {delay}s",
                                flush=True,
                            )

                _write_status(status_path, {
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "supervisor": "RUNNING",
                    "paper_only": True,
                    "broker_orders_placed": 0,
                    "workers": {
                        name: {
                            "state": "RUNNING" if name in children else "RESTART_WAIT",
                            "pid": children[name].pid if name in children else None,
                            "restart_count": restart_counts[name],
                            "last_exit_code": last_exit_codes[name],
                            "last_error": last_errors[name],
                            "next_restart_in_seconds": max(
                                0, round(next_start[name] - time.monotonic(), 1)
                            ) if name not in children else 0,
                        }
                        for name in workers
                    },
                })
                time.sleep(poll_seconds)
        finally:
            stopping = True
            for name, child in children.items():
                if child.poll() is None:
                    child.terminate()
            for child in children.values():
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
            _write_status(status_path, {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "supervisor": "STOPPED",
                "paper_only": True,
                "broker_orders_placed": 0,
                "workers": {
                    name: {
                        "state": "STOPPED",
                        "restart_count": restart_counts[name],
                        "last_exit_code": last_exit_codes[name],
                        "last_error": last_errors[name],
                    }
                    for name in workers
                },
            })
            for sig, handler in previous_handlers.items():
                signal.signal(sig, handler)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Restart WealthPilot Paper workers after unexpected process exits."
    )
    parser.add_argument("--enable", action="store_true",
                        help="Explicitly opt in to supervising background Paper workers.")
    parser.add_argument("--workers", default="monitor,instruments,cash,fno,news",
                        help="Comma-separated workers: monitor,instruments,cash,fno,news.")
    parser.add_argument("--monitor-interval", type=int, default=30,
                        help="Monitor interval in seconds (10-300).")
    parser.add_argument("--fno-interval", type=int, default=300,
                        help="F&O scan interval in seconds (60-1800).")
    parser.add_argument("--cash-interval", type=int, default=300,
                        help="NSE cash scan interval in seconds (60-1800).")
    parser.add_argument("--news-interval", type=int, default=300,
                        help="News collection interval in seconds (60-3600).")
    parser.add_argument("--instrument-interval", type=int, default=21600,
                        help="NSE/NFO instrument refresh interval in seconds (3600-86400).")
    parser.add_argument("--status-file", default="data/worker_supervisor_status.json")
    parser.add_argument("--initial-restart-delay", type=int, default=2)
    parser.add_argument("--max-restart-delay", type=int, default=60)
    args = parser.parse_args()
    if not args.enable:
        parser.error("Supervisor is OFF by default; pass --enable explicitly.")
    workers = tuple(item.strip().lower() for item in args.workers.split(",") if item.strip())
    run_supervisor(
        workers=workers,
        monitor_interval_seconds=args.monitor_interval,
        fno_interval_seconds=args.fno_interval,
        cash_interval_seconds=args.cash_interval,
        news_interval_seconds=args.news_interval,
        instrument_interval_seconds=args.instrument_interval,
        status_file=args.status_file,
        initial_restart_delay=args.initial_restart_delay,
        max_restart_delay=args.max_restart_delay,
    )


if __name__ == "__main__":
    main()
