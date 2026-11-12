
"""Read-only background synchronisation worker for Zerodha."""

import logging
import time

from brokers.zerodha.worker_lock import worker_lock
from brokers.zerodha.client import get_authenticated_client
from brokers.zerodha.snapshot_store import (
    initialize_database,
    save_failure,
    save_success,
)

logger = logging.getLogger(__name__)

# Dataset name -> (client method, polling interval in seconds)
SYNC_SCHEDULE = {
    "positions": ("positions", 5),
    "orders": ("orders", 5),
    "trades": ("trades", 5),
    "margins": ("margins", 30),
    "holdings": ("holdings", 60),
    "profile": ("profile", 900),
}

RATE_LIMIT_COOLDOWN_SECONDS = 10


def _is_session_error(error):
    """Identify errors that usually require a fresh Zerodha login."""
    status_code = getattr(error, "status_code", None)
    error_name = type(error).__name__.lower()

    return status_code == 403 or "token" in error_name


def _is_rate_limit_error(error):
    """Identify Zerodha HTTP 429 responses."""
    return getattr(error, "status_code", None) == 429



def run_sync_cycle(client, db_path=None, datasets=None):
    """
    Execute one synchronisation cycle.

    A rate-limit response stops the cycle immediately.
    Remaining datasets are marked SKIPPED.
    """
    selected = datasets if datasets is not None else list(SYNC_SCHEDULE)
    results = {}

    for index, dataset in enumerate(selected):
        if dataset not in SYNC_SCHEDULE:
            raise ValueError(f"Unknown sync dataset: {dataset}")

        method_name, _interval = SYNC_SCHEDULE[dataset]

        try:
            payload = getattr(client, method_name)()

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

            if _is_session_error(error):
                results["stop_worker"] = True
                for remaining in selected[index + 1:]:
                    results[remaining] = "SKIPPED"
                break

            if _is_rate_limit_error(error):
                results["rate_limited"] = True

                for remaining in selected[index + 1:]:
                    results[remaining] = "SKIPPED"

                break

    return results


def _run_worker():
    """Run the scheduled synchronisation loop until stopped."""
    initialize_database()

    logger.info("Starting WealthPilot Zerodha sync worker")

    try:
        client = get_authenticated_client()
    except Exception:
        logger.exception(
            "Could not authenticate. Complete Zerodha login before starting."
        )
        return

    next_run = {
        dataset: 0.0 for dataset in SYNC_SCHEDULE
    }

    while True:
        now = time.monotonic()

        due_datasets = [
            dataset
            for dataset in SYNC_SCHEDULE
            if now >= next_run[dataset]
        ]

        if not due_datasets:
            time.sleep(0.5)
            continue

        results = run_sync_cycle(
            client,
            datasets=due_datasets,
        )

        if results.get("stop_worker"):
            logger.error(
                "Zerodha session appears invalid or expired. "
                "Worker stopped; log in again before restarting."
            )
            break

        completed_at = time.monotonic()

        if results.get("rate_limited"):
            logger.warning(
                "Zerodha rate limit reached. Cooling down for %s seconds.",
                RATE_LIMIT_COOLDOWN_SECONDS,
            )

            for dataset in due_datasets:
                next_run[dataset] = (
                    completed_at + RATE_LIMIT_COOLDOWN_SECONDS
                )

            time.sleep(RATE_LIMIT_COOLDOWN_SECONDS)
            continue

        for dataset in due_datasets:
            if results.get(dataset) in ("OK", "ERROR"):
                interval = SYNC_SCHEDULE[dataset][1]
                next_run[dataset] = completed_at + interval


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )

    try:
        with worker_lock():
            _run_worker()
    except RuntimeError as error:
        logger.error("%s", error)
    
