"""
Tests for main() in ingestion/adzuna/fetcher.py: which searches still run after one
of them fails. Also: our key must never show up in the log. Adzuna is faked, nothing
is sent or saved.
"""
import re
from concurrent.futures import Future

import pytest
import requests
import responses

import ingestion.adzuna.fetcher as adzuna
from maintenance import canary


class OneByOne:
    """Takes the place of the threads: each search starts only after the result of the
    one before was read. So the number of requests is always the same."""
    def __init__(self, max_workers):
        self.tasks = []

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return False

    def submit(self, fn, *args):
        future = Future()
        self.tasks.append((future, fn, args))
        return future

    def shutdown(self, wait, cancel_futures):
        assert cancel_futures
        self.tasks.clear()

    def results(self, futures):
        while self.tasks:
            future, fn, args = self.tasks.pop(0)
            try:
                future.set_result(fn(*args))
            except Exception as e:
                future.set_exception(e)
            yield future


@pytest.fixture
def run(monkeypatch):
    """Run all searches. `answer(country)` gives the status code Adzuna replies with, or
    an error to raise. Returns the countries whose jobs were saved, and the number of
    requests."""
    threads = OneByOne(max_workers=3)
    monkeypatch.setattr(adzuna, "ThreadPoolExecutor", lambda max_workers: threads)
    monkeypatch.setattr(adzuna, "as_completed", threads.results)
    monkeypatch.setattr(adzuna, "ADZUNA_APP_ID", "test_id")
    monkeypatch.setattr(adzuna, "ADZUNA_APP_KEY", "test_key")
    monkeypatch.setattr(adzuna._BUCKET, "acquire", lambda: None)
    monkeypatch.setattr(adzuna.time, "sleep", lambda seconds: None)
    saved = []
    monkeypatch.setattr(adzuna, "clean_and_save", lambda jobs, source, mp: saved.extend(jobs))

    def _run(answer):
        def reply(request):
            country = re.search(r"/jobs/(..)/", request.url)[1]
            status = answer(country)
            if isinstance(status, Exception):
                raise status
            return status, {}, f'{{"results": [{{"id": "{country}", "title": "Developer"}}]}}'

        with responses.RequestsMock() as mock:
            mock.add_callback(responses.GET, re.compile(r"https://api\.adzuna\.com/.*"), reply)
            adzuna.main()
            return {job["source_job_id"][4:] for job in saved}, len(mock.calls)

    return _run


def test_server_error_in_one_country_keeps_the_others(run):
    countries, _ = run(lambda country: 503 if country == "au" else 200)
    assert countries == set(adzuna.COUNTRIES) - {"au"}


def test_used_up_limit_stops_the_run(run):
    countries, requests_sent = run(lambda country: 429)
    assert countries == set()
    assert requests_sent == adzuna.MAX_RETRIES  # only the first search


def test_adzuna_completely_down_stops_the_run(run):
    countries, requests_sent = run(lambda country: 503)
    assert countries == set()
    assert requests_sent == adzuna.MAX_FAILED_SEARCHES * adzuna.MAX_RETRIES


def test_connection_errors_count_as_failed_searches(run, capsys):
    countries, requests_sent = run(lambda country: requests.ConnectionError("no network"))
    assert countries == set()
    assert requests_sent == adzuna.MAX_FAILED_SEARCHES
    assert f"{adzuna.MAX_FAILED_SEARCHES} of 180 Adzuna searches failed" in capsys.readouterr().out


def test_missing_keys_count_as_a_failure(monkeypatch):
    monkeypatch.setattr(adzuna, "ADZUNA_APP_KEY", "")
    with pytest.raises(RuntimeError, match="not set"):
        adzuna.main()


@pytest.fixture
def no_connection(monkeypatch):
    """Adzuna can't be reached. The error holds the full address, as a real one does."""
    def fail(url, params=None, **kwargs):
        full_url = requests.Request("GET", url, params=params).prepare().url
        raise requests.ConnectionError(f"Max retries exceeded with url: {full_url}")
    monkeypatch.setattr(requests, "get", fail)


def test_key_is_not_in_the_ingestion_log(no_connection, monkeypatch, capsys):
    monkeypatch.setattr(adzuna, "ADZUNA_APP_ID", "fake-id")
    monkeypatch.setattr(adzuna, "ADZUNA_APP_KEY", "fake-key")
    with pytest.raises(adzuna.SearchFailed):
        adzuna.fetch_adzuna_jobs("in", "developer", max_pages=1)
    log = capsys.readouterr().out
    assert "ConnectionError" in log
    assert "fake-id" not in log and "fake-key" not in log


def test_key_is_not_in_the_weekly_check(no_connection, monkeypatch, capsys):
    monkeypatch.setenv("ADZUNA_APP_ID", "fake-id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "fake-key")
    monkeypatch.setattr(canary, "PROBES", {"adzuna": canary.probe_adzuna})
    monkeypatch.setattr(canary.time, "sleep", lambda seconds: None)
    assert canary.main() == 1
    log = capsys.readouterr().out
    assert "ConnectionError" in log
    assert "fake-id" not in log and "fake-key" not in log
