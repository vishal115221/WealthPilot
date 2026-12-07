import time

import scanner.market_scan_jobs as jobs


def test_market_scan_job_accepts_initial_progress_without_symbol(monkeypatch, tmp_path):
    def fake_scan(instruments, *, horizon, progress_callback, **kwargs):
        progress_callback({
            "stage": "HISTORICAL_ANALYSIS_START",
            "completed": 0,
            "total": len(instruments),
            "symbols_fetched": 0,
            "horizon": horizon,
            "workers": 4,
        })
        return {"status": "COMPLETED", "universe_count": len(instruments)}

    monkeypatch.setattr(
        "scanner.full_market_scan.run_full_nse_horizon_scan", fake_scan
    )
    db_path = tmp_path / "market_scan_jobs.db"
    job_id = jobs.create_market_scan_job(db_path=db_path)
    jobs.run_market_scan_job(
        job_id, [object()], horizon="SWING", db_path=db_path
    )

    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        job = jobs.get_market_scan_job(job_id, db_path=db_path)
        if job["status"] in {"COMPLETED", "FAILED"}:
            break
        time.sleep(0.01)

    assert job["status"] == "COMPLETED"
    assert job["progress_completed"] == 0
    assert job["progress_total"] == 1
    assert job["current_symbol"] is None
    assert job["result"]["universe_count"] == 1
