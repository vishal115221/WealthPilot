
"""Freshness calculations for WealthPilot account snapshots."""

from datetime import datetime, timezone

from brokers.zerodha.sync_worker import SYNC_SCHEDULE


def get_freshness_status(snapshot, now=None):
    """
    Classify snapshot freshness using its dataset polling interval.

    FRESH:   age <= 2 polling intervals
    DELAYED: age <= 4 polling intervals
    STALE:   age > 4 polling intervals
    NO DATA: no successful snapshot exists
    """
    if not snapshot or not snapshot.get("last_good_at"):
        return {
            "status": "NO DATA",
            "age_seconds": None,
        }

    dataset = snapshot["dataset"]

    if dataset not in SYNC_SCHEDULE:
        raise ValueError(f"Unknown dataset: {dataset}")

    interval = SYNC_SCHEDULE[dataset][1]

    fetched_at = datetime.fromisoformat(
        snapshot["last_good_at"]
    )

    current_time = now or datetime.now(timezone.utc)

    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=timezone.utc)

    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)

    age_seconds = max(
        0,
        (current_time - fetched_at).total_seconds(),
    )

    if age_seconds <= interval * 2:
        status = "FRESH"
    elif age_seconds <= interval * 4:
        status = "DELAYED"
    else:
        status = "STALE"

    return {
        "status": status,
        "age_seconds": round(age_seconds, 1),
    }
