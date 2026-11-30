import json
import signal
import sys

import paper_trading.worker_supervisor as supervisor

import pytest

from paper_trading.worker_supervisor import (
    restart_delay_seconds,
    run_supervisor,
    worker_command,
)


def test_supervisor_builds_explicit_paper_worker_commands():
    monitor = worker_command("monitor", interval_seconds=30)
    fno = worker_command("fno", interval_seconds=300)
    cash = worker_command("cash", interval_seconds=300)
    instruments = worker_command("instruments", interval_seconds=21600)

    assert monitor[:3] == [sys.executable, "-m", "paper_trading.monitor_worker"]
    assert monitor[-2:] == ["--interval", "30"]
    assert "--enable" in monitor
    assert fno[:3] == [sys.executable, "-m", "scanner.fno_worker"]
    assert fno[-2:] == ["--interval", "300"]
    assert "--enable" in fno
    assert cash[:3] == [sys.executable, "-m", "scanner.cash_worker"]
    assert cash[-2:] == ["--interval", "300"]
    assert "--enable" in cash
    assert instruments[:3] == [sys.executable, "-m", "instruments.refresh_worker"]
    assert instruments[-2:] == ["--interval", "21600"]
    assert "--enable" in instruments


@pytest.mark.parametrize(
    ("name", "interval"),
    [("monitor", 9), ("monitor", 301), ("fno", 59), ("fno", 1801), ("cash", 59), ("cash", 1801), ("instruments", 3599), ("instruments", 86401)],
)
def test_worker_command_rejects_invalid_intervals(name, interval):
    with pytest.raises(ValueError):
        worker_command(name, interval_seconds=interval)


def test_worker_command_rejects_unknown_worker():
    with pytest.raises(ValueError, match="Unsupported worker"):
        worker_command("live-trader", interval_seconds=30)


def test_restart_backoff_is_exponential_and_capped():
    assert restart_delay_seconds(1) == 2
    assert restart_delay_seconds(2) == 4
    assert restart_delay_seconds(3) == 8
    assert restart_delay_seconds(20) == 60


@pytest.mark.parametrize("count", [0, -1, True, 1.5])
def test_restart_backoff_rejects_invalid_restart_count(count):
    with pytest.raises(ValueError):
        restart_delay_seconds(count)


def test_supervisor_requires_explicit_worker_selection_and_unique_names(tmp_path):
    with pytest.raises(ValueError, match="one or more unique"):
        run_supervisor(workers=(), status_file=tmp_path / "status.json")
    with pytest.raises(ValueError, match="one or more unique"):
        run_supervisor(
            workers=("monitor", "monitor"),
            status_file=tmp_path / "status.json",
        )


def test_supervisor_rejects_unknown_worker_before_starting(tmp_path):
    with pytest.raises(ValueError, match="Unsupported worker"):
        run_supervisor(
            workers=("live",),
            status_file=tmp_path / "status.json",
        )


def test_supervisor_rejects_invalid_worker_interval_before_starting(tmp_path):
    with pytest.raises(ValueError, match="monitor interval"):
        run_supervisor(
            workers=("monitor",),
            monitor_interval_seconds=5,
            status_file=tmp_path / "status.json",
        )
    with pytest.raises(ValueError, match="fno interval"):
        run_supervisor(
            workers=("fno",),
            fno_interval_seconds=30,
            status_file=tmp_path / "status.json",
        )


def test_supervisor_status_file_is_json_and_atomic(tmp_path, monkeypatch):
    from paper_trading.worker_supervisor import _write_status

    status_file = tmp_path / "state" / "workers.json"
    _write_status(status_file, {
        "supervisor": "RUNNING",
        "paper_only": True,
        "broker_orders_placed": 0,
    })

    assert json.loads(status_file.read_text(encoding="utf-8")) == {
        "supervisor": "RUNNING",
        "paper_only": True,
        "broker_orders_placed": 0,
    }
    assert not status_file.with_suffix(".json.tmp").exists()



def test_supervisor_records_and_retries_worker_launch_failure(tmp_path, monkeypatch):
    handlers = {}
    original_signal = signal.signal

    class NoopLock:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def capture_signal(sig, handler):
        if callable(handler):
            handlers[sig] = handler
        return original_signal(sig, handler)

    def fail_to_start(command):
        raise OSError("simulated executable launch failure")

    def stop_after_first_cycle(seconds):
        handlers[signal.SIGINT](signal.SIGINT, None)

    monkeypatch.setattr(supervisor, "_ProcessLock", NoopLock)
    monkeypatch.setattr(supervisor.signal, "signal", capture_signal)
    monkeypatch.setattr(supervisor.subprocess, "Popen", fail_to_start)
    monkeypatch.setattr(supervisor.time, "sleep", stop_after_first_cycle)

    status_file = tmp_path / "supervisor.json"
    supervisor.run_supervisor(
        workers=("monitor",),
        status_file=status_file,
        poll_seconds=0.01,
    )

    state = json.loads(status_file.read_text(encoding="utf-8"))
    worker = state["workers"]["monitor"]
    assert state["supervisor"] == "STOPPED"
    assert worker["restart_count"] == 1
    assert worker["last_exit_code"] is None
    assert "simulated executable launch failure" in worker["last_error"]


def test_instrument_refresh_worker_reconciles_both_exchanges(monkeypatch):
    from types import SimpleNamespace
    import instruments.refresh_worker as refresh

    calls = []

    def fake_refresh(client, store, *, exchange):
        calls.append(exchange)
        return SimpleNamespace(
            received_count=10, imported_count=8, inserted_count=1,
            updated_count=2, unchanged_count=5, deactivated_count=0,
            skipped_count=2,
        )

    monkeypatch.setattr(refresh.ZerodhaInstrumentImporter, "fetch_and_refresh", fake_refresh)
    result = refresh.run_refresh_cycle(client=object(), store=object())

    assert calls == ["NSE", "NFO"]
    assert result["status"] == "COMPLETED"
    assert result["exchanges"]["NSE"]["imported"] == 8
    assert result["exchanges"]["NFO"]["status"] == "COMPLETED"
    assert result["broker_orders_placed"] == 0
