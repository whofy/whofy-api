"""
Tests for ingestion/runner.py, which ingest_api.py and ingest_scrapers.py use.

Guards Fix #6 (F-03) — source failure visibility:
  - run_source_concurrently returns a structured result dict (name/status/duration/error)
  - Successful fetchers → status="success", error=None
  - Raising fetchers → status="failed", error captured (not re-raised)
  - Duration always measured
  - Every fetcher receives the shared mp_executor
  - run_ingestion skips cleanup only when every source failed
  - run_ingestion exits with status 1 when any source failed
"""

import pytest


# ─────────────────────────────────────────────────────────────
# run_source_concurrently — the core F-03 contract
# ─────────────────────────────────────────────────────────────

def test_run_source_success_returns_success_dict():
    from ingestion.runner import run_source_concurrently

    def fake_fetcher(mp_executor=None):
        return None

    result = run_source_concurrently("TestSource", fake_fetcher, is_heavy=False)

    assert result["name"] == "TestSource"
    assert result["status"] == "success"
    assert result["error"] is None
    assert isinstance(result["duration"], float)
    assert result["duration"] >= 0


def test_run_source_captures_exception_as_failed():
    """
    F-03 regression guard — a raising fetcher must NOT propagate the exception.
    It must be captured in the result dict so the runner can decide what to do.
    """
    from ingestion.runner import run_source_concurrently

    def failing_fetcher(mp_executor=None):
        raise ConnectionError("simulated network failure")

    result = run_source_concurrently("BrokenSource", failing_fetcher, is_heavy=False)

    assert result["name"] == "BrokenSource"
    assert result["status"] == "failed"
    assert "simulated network failure" in result["error"]
    assert isinstance(result["duration"], float)


def test_run_source_measures_duration_nontrivial():
    import time
    from ingestion.runner import run_source_concurrently

    def slow_fetcher(mp_executor=None):
        time.sleep(0.05)

    result = run_source_concurrently("SlowSource", slow_fetcher, is_heavy=False)
    assert result["duration"] >= 0.04


def test_run_source_passes_the_shared_mp_executor():
    """Every fetcher must receive the shared pool."""
    from ingestion.runner import run_source_concurrently

    seen_kwargs = {}

    def fetcher_with_mp(mp_executor=None):
        seen_kwargs["mp_executor"] = mp_executor

    sentinel = object()
    result = run_source_concurrently("MPSource", fetcher_with_mp, is_heavy=False, mp_executor=sentinel)

    assert result["status"] == "success"
    assert seen_kwargs["mp_executor"] is sentinel


# ─────────────────────────────────────────────────────────────
# run_ingestion — the failure-gating behavior
# ─────────────────────────────────────────────────────────────


class _FakeProcessPoolExecutor:
    """Drop-in replacement for ProcessPoolExecutor that avoids subprocess spawn."""
    def __init__(self, *args, **kwargs):
        pass
    def __enter__(self):
        return self
    def __exit__(self, exc_type, exc_val, exc_tb):
        return False
    def map(self, fn, iterable, chunksize=1):
        return map(fn, iterable)


@pytest.fixture
def _stub_runner_dependencies(monkeypatch):
    """
    Stub every I/O-touching or subprocess-spawning dependency inside run_ingestion
    so we can drive it with fake sources and observe the failure-gating logic.
    """
    calls = {"check_database": 0, "cleanup": 0}

    monkeypatch.setattr("ingestion.runner.check_database", lambda: calls.__setitem__("check_database", calls["check_database"] + 1))
    monkeypatch.setattr("ingestion.runner.cleanup_old_data", lambda: (
        calls.__setitem__("cleanup", calls["cleanup"] + 1),
        {"expired": 0, "deleted": 0, "rejections_deleted": 0},
    )[1])
    monkeypatch.setattr("ingestion.runner.get_collection_stats", lambda: {"total_jobs": 0, "per_source": {}})

    # Avoid real subprocess spawn (slow on Windows, picklability issues with lambdas)
    monkeypatch.setattr("ingestion.runner.ProcessPoolExecutor", _FakeProcessPoolExecutor)

    return calls


def _ok(mp_executor=None):
    return None


def test_run_ingestion_all_success_runs_cleanup(_stub_runner_dependencies):
    """When every source succeeds, cleanup MUST run and the process MUST NOT exit with error."""
    from ingestion.runner import run_ingestion
    run_ingestion("Test", [("A", _ok, True), ("B", _ok, False)])  # should NOT raise SystemExit

    assert _stub_runner_dependencies["check_database"] == 1
    assert _stub_runner_dependencies["cleanup"] == 1


def test_run_ingestion_still_cleans_up_when_one_source_fails(_stub_runner_dependencies):
    """
    One flaky source must NOT switch off retention.

    Cleanup used to be skipped whenever any source failed. Deletion requires
    RETENTION_DAYS of consecutive staleness, so a single failed run can't
    delete anything — but skipping cleanup let the collection grow past the
    storage budget cleanup exists to protect.

    The run is still marked failed (exit 1) so CI goes red and watchers get
    an email.
    """
    def failing_fetcher(mp_executor=None):
        raise RuntimeError("Adzuna API down")

    from ingestion.runner import run_ingestion
    with pytest.raises(SystemExit) as exc_info:
        run_ingestion("Test", [("A", _ok, True), ("B", failing_fetcher, False)])

    assert exc_info.value.code == 1
    assert _stub_runner_dependencies["check_database"] == 1
    assert _stub_runner_dependencies["cleanup"] == 1


def test_run_ingestion_skips_cleanup_when_every_source_fails(_stub_runner_dependencies):
    """
    Total failure is different from a flaky source — it means no network or no
    DB. Skip cleanup rather than issue deletes against a broken environment.
    """
    def failing_fetcher(mp_executor=None):
        raise RuntimeError("no network")

    from ingestion.runner import run_ingestion
    with pytest.raises(SystemExit) as exc_info:
        run_ingestion("Test", [("A", failing_fetcher, True), ("B", failing_fetcher, False)])

    assert exc_info.value.code == 1
    assert _stub_runner_dependencies["cleanup"] == 0


def test_daily_run_has_every_active_source(pg):
    """The sources marked active in the database are the ones we collect daily."""
    import ingest_api
    import ingest_scrapers

    daily = {name.lower() for name, _, _ in ingest_api.SOURCES}
    active = {r["name"].lower() for r in pg.execute("select name from public.job_sources where is_active")}
    everything = pg.execute("select count(*) as n from public.job_sources").fetchone()["n"]

    assert daily == active
    assert len(ingest_api.SOURCES) + len(ingest_scrapers.SOURCES) == everything
