"""
Tests for main() in ingestion/adzuna/fetcher.py: which searches still run after one
of them fails. Also: our key must never show up in the log. Adzuna is faked, nothing
is sent or saved.
"""
import re

import pytest
import requests
import responses

import ingestion.adzuna.fetcher as adzuna
from maintenance import canary


@pytest.fixture
def run(monkeypatch):
    """Run all searches. `answer(country)` gives the status code Adzuna replies with.
    Returns the countries whose jobs were saved, and the number of requests."""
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
    assert requests_sent < 60  # all 180 searches would be 540


def test_adzuna_completely_down_stops_the_run(run):
    countries, requests_sent = run(lambda country: 503)
    assert countries == set()
    assert requests_sent < 200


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
