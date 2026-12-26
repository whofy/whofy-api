"""Tests for server-side sort on /api/matches.

The Company (A-Z) sort was once client-side only, applied to the 15 rows on the
current page, so page 2 restarted the alphabet. The server orders everything.
"""
from datetime import datetime, timedelta, timezone

import pytest


@pytest.fixture
def companies(client, seed_job):
    now = datetime.now(timezone.utc)
    for name, days in (("Zephyr Labs", 7), ("acme corp", 0), ("037 PitchBook", 2),
                       ("*MongoDB", 3), ("Bloom", 5), ("株式会社", 6)):
        seed_job(company=name, posted_at=now - timedelta(days=days))
    return lambda query="": [j["company"] for j in client.get(f"/api/matches{query}").json()["jobs"]]


A_TO_Z = ["acme corp", "Bloom", "*MongoDB", "Zephyr Labs", "株式会社", "037 PitchBook"]


def test_default_is_newest_first(companies):
    newest = ["acme corp", "037 PitchBook", "*MongoDB", "Bloom", "株式会社", "Zephyr Labs"]
    assert companies() == newest
    assert companies("?sort=newest") == newest
    assert companies("?sort=foo") == newest  # unknown value: sensible order, no error


def test_company_sort_ignores_case_and_symbols_and_puts_digits_last(companies):
    assert companies("?sort=company") == A_TO_Z


def test_company_sort_continues_across_pages(companies):
    pages = [companies(f"?sort=company&limit=2&skip={s}") for s in (0, 2, 4)]
    assert sum(pages, []) == A_TO_Z


def test_undated_jobs_come_last(client, seed_job):
    seed_job(title="undated", posted_at=None)
    seed_job(title="dated")
    assert [j["title"] for j in client.get("/api/matches").json()["jobs"]] == ["dated", "undated"]
