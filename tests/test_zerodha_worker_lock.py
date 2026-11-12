
import pytest

from brokers.zerodha.worker_lock import worker_lock


def test_worker_lock_can_be_acquired_and_released(tmp_path):
    lock_path = tmp_path / "worker.lock"

    with worker_lock(lock_path):
        assert lock_path.exists()

    # Lock should be released after leaving the context.
    with worker_lock(lock_path):
        assert lock_path.exists()


def test_second_worker_cannot_acquire_existing_lock(tmp_path):
    lock_path = tmp_path / "worker.lock"

    with worker_lock(lock_path):
        with pytest.raises(RuntimeError, match="already running"):
            with worker_lock(lock_path):
                pass
