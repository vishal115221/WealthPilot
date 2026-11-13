"""Independent, read-only Zerodha account synchronisation worker."""

import logging
import threading
import time
from datetime import datetime, timezone

from brokers.zerodha.client import get_authenticated_client
from brokers.zerodha.snapshot_store import (
    DEFAULT_DB_PATH,
    initialize_database,
    save_failure,
    save_success,
    archive_live_orders,
    archive_live_trades,
    start_worker_health,
    update_worker_health,
)
from brokers.zerodha.worker_lock import worker_lock

logger = logging.getLogger(__name__)

# Dataset -> (Kite client method, polling interval in seconds)
SYNC_SCHEDULE = {
    "positions": ("positions", 5),
    "orders": ("orders", 5),
    "trades": ("trades", 5),
    "margins": ("margins", 30),
    "holdings": ("holdings", 60),
    "profile": ("profile", 900),
}
RATE_LIMIT_COOLDOWN_SECONDS = 10
IDLE_SLEEP_SECONDS = 0.5


def _utc_timestamp():
    return datetime.now(timezone.utc).isoformat()


def _is_session_error(error):
    status_code = getattr(error, "status_code", None)
    name = type(error).__name__.lower()
    message = str(error).lower()
    return (
        status_code in (401, 403)
        or "token" in name
        or ("token" in message and ("invalid" in message or "expired" in message))
    )


def _is_rate_limit_error(error):
    return getattr(error, "status_code", None) == 429


def run_sync_cycle(client, db_path=None, datasets=None):
    """Fetch selected datasets once; never calls order-writing endpoints."""
    selected = list(datasets) if datasets is not None else list(SYNC_SCHEDULE)
    unknown = [name for name in selected if name not in SYNC_SCHEDULE]
    if unknown:
        raise ValueError(f"Unknown sync dataset(s): {', '.join(unknown)}")

    results = {}
    for index, dataset in enumerate(selected):
        method_name, _interval = SYNC_SCHEDULE[dataset]
        try:
            payload = getattr(client, method_name)()
            if dataset == "orders":
                if db_path is None:
                    archive_live_orders(payload)
                else:
                    archive_live_orders(payload, db_path)
            elif dataset == "trades":
                if db_path is None:
                    archive_live_trades(payload)
                else:
                    archive_live_trades(payload, db_path)
            if db_path is None:
                save_success(dataset, payload)
            else:
                save_success(dataset, payload, db_path)
            results[dataset] = "OK"
            logger.info("Synced %s successfully", dataset)
        except Exception as error:
            if db_path is None:
                save_failure(dataset, error)
            else:
                save_failure(dataset, error, db_path)
            results[dataset] = "ERROR"
            logger.exception("Failed to sync %s", dataset)

            remaining = selected[index + 1:]
            if _is_session_error(error):
                results["stop_worker"] = True
                results.update({name: "SKIPPED" for name in remaining})
                break
            if _is_rate_limit_error(error):
                results["rate_limited"] = True
                results.update({name: "SKIPPED" for name in remaining})
                break
    return results


def _record_cycle_health(results, db_path):
    now = _utc_timestamp()
    dataset_results = [
        value for key, value in results.items() if key in SYNC_SCHEDULE
    ]
    failed = [
        key for key, value in results.items()
        if key in SYNC_SCHEDULE and value == "ERROR"
    ]
    complete_success = bool(dataset_results) and all(
        value == "OK" for value in dataset_results
    )

    if results.get("stop_worker"):
        status = "ERROR"
        error = "Zerodha session invalid or expired; re-authentication required."
    elif results.get("rate_limited"):
        status = "RUNNING"
        error = "Zerodha rate limit reached; worker entered cooldown."
    elif failed:
        status = "RUNNING"
        error = "Sync failed for: " + ", ".join(failed)
    else:
        status = "RUNNING"
        error = None

    update_worker_health(
        status,
        last_cycle_at=now,
        last_success_at=now if complete_success else None,
        last_error=error,
        db_path=db_path,
    )


def run_worker_loop(
    client,
    stop_event,
    db_path=DEFAULT_DB_PATH,
    sleep_fn=None,
    monotonic_fn=None,
):
    """Run the scheduler until stop_event is set; caller owns the process lock."""
    sleep_fn = sleep_fn or time.sleep
    monotonic_fn = monotonic_fn or time.monotonic
    initialize_database(db_path)
    start_worker_health(db_path)
    next_run = {dataset: 0.0 for dataset in SYNC_SCHEDULE}

    try:
        while not stop_event.is_set():
            now = monotonic_fn()
            due = [
                dataset for dataset in SYNC_SCHEDULE
                if now >= next_run[dataset]
            ]

            if not due:
                # Use injected sleep so tests can control the loop.
                sleep_fn(IDLE_SLEEP_SECONDS)
                continue

            results = run_sync_cycle(client, db_path, due)
            _record_cycle_health(results, db_path)

            if results.get("stop_worker"):
                logger.error(
                    "Zerodha session invalid/expired. Log in again before restarting."
                )
                break

            completed_at = monotonic_fn()
            if results.get("rate_limited"):
                logger.warning(
                    "Rate limit reached; cooling down for %s seconds.",
                    RATE_LIMIT_COOLDOWN_SECONDS,
                )
                for dataset in due:
                    next_run[dataset] = (
                        completed_at + RATE_LIMIT_COOLDOWN_SECONDS
                    )
                sleep_fn(RATE_LIMIT_COOLDOWN_SECONDS)
                continue

            for dataset in due:
                if results.get(dataset) in ("OK", "ERROR"):
                    next_run[dataset] = (
                        completed_at + SYNC_SCHEDULE[dataset][1]
                    )
    finally:
        update_worker_health("STOPPED", db_path=db_path)
        logger.info("Zerodha sync worker stopped.")


def run_worker(db_path=DEFAULT_DB_PATH):
    """Acquire the single-instance lock, authenticate, and run the worker."""
    initialize_database(db_path)
    stop_event = threading.Event()
    try:
        with worker_lock():
            logger.info("Starting WealthPilot Zerodha sync worker.")
            try:
                client = get_authenticated_client()
            except Exception as error:
                logger.exception("Authentication failed; complete Zerodha login.")
                update_worker_health(
                    "ERROR",
                    last_error=f"Authentication failed: {error}",
                    db_path=db_path,
                )
                return

            try:
                run_worker_loop(client, stop_event, db_path=db_path)
            except KeyboardInterrupt:
                logger.info("Shutdown requested (Ctrl+C).")
                stop_event.set()
                # run_worker_loop's finally block records STOPPED on interruption.
    except RuntimeError as error:
        logger.error("%s", error)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    run_worker()
