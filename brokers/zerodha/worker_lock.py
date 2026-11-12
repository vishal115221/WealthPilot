
"""Cross-platform single-instance lock for the Zerodha sync worker."""

from contextlib import contextmanager
from pathlib import Path


@contextmanager
def worker_lock(lock_path="data/wealthpilot_sync.lock"):
    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("a+b") as lock_file:
        lock_file.seek(0, 2)

        if lock_file.tell() == 0:
            lock_file.write(b"\0")
            lock_file.flush()

        lock_file.seek(0)

        try:
            if __import__("os").name == "nt":
                import msvcrt
                msvcrt.locking(
                    lock_file.fileno(), msvcrt.LK_NBLCK, 1
                )
            else:
                import fcntl
                fcntl.flock(
                    lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB
                )
        except (OSError, BlockingIOError) as error:
            raise RuntimeError(
                "Another WealthPilot sync worker is already running."
            ) from error

        try:
            yield
        finally:
            lock_file.seek(0)

            if __import__("os").name == "nt":
                import msvcrt
                msvcrt.locking(
                    lock_file.fileno(), msvcrt.LK_UNLCK, 1
                )
            else:
                import fcntl
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
