"""Tests for the filters on /api/matches, run against real rows.

Guards a few historical bugs:
  - Filtering on `posted_at` alone hid every Lever job, because we stored them
    without a post date.
  - Picking a location and a date together silently dropped one of them.
  - "Bengaluru, India" must stay one place, not "Bengaluru" or "India".
"""
from datetime import datetime, timedelta, timezone

import pytest


@pytest.fixture
def found(client):
    def _found(**filters):
        body = client.get("/api/matches", params=filters).json()
        assert body["total"] == len(body["jobs"])
        return {j["title"] for j in body["jobs"]}
    return _found


def _ago(days):
    return datetime.now(timezone.utc) - timedelta(days=days)


def test_no_filters_returns_everything(found, seed_job):
    seed_job(title="A")
    seed_job(title="B")
    assert found() == {"A", "B"}


def test_source_one_or_several(found, seed_job):
    for source in ("lever", "ashby", "adzuna"):
        seed_job(title=source, source_id=source)
    assert found(source="lever") == {"lever"}
    assert found(source="lever|ashby") == {"lever", "ashby"}


def test_work_type_and_experience(found, seed_job):
    seed_job(title="A", work_type="Remote", experience_level="Junior")
    seed_job(title="B", work_type="Hybrid", experience_level="Senior")
    seed_job(title="C", work_type="On-site", experience_level="Junior")
    assert found(type="Remote") == {"A"}
    assert found(type="Remote|Hybrid") == {"A", "B"}
    assert found(experience="Junior") == {"A", "C"}
    assert found(type="Remote|Hybrid", experience="Junior") == {"A"}


def test_city_and_country_must_both_match(found, seed_job):
    seed_job(title="blr", location="Bengaluru, India")
    seed_job(title="pune", location="Pune, India")
    seed_job(title="both", location="Berlin, Germany; Pune, India")
    assert found(location="Pune, India") == {"pune", "both"}
    assert found(location="india") == {"blr", "pune", "both"}


def test_several_locations_mean_any_of_them(found, seed_job):
    seed_job(title="blr", location="Bengaluru, India")
    seed_job(title="remote", location="Remote")
    seed_job(title="berlin", location="Berlin, Germany")
    assert found(location="Bengaluru, India|Remote") == {"blr", "remote"}


def test_posted_uses_added_at_when_the_source_gives_no_date(found, seed_job):
    seed_job(title="new", posted_at=_ago(2))
    seed_job(title="old", posted_at=_ago(10), added_at=_ago(1))
    seed_job(title="undated new", posted_at=None, added_at=_ago(2))
    seed_job(title="undated old", posted_at=None, added_at=_ago(10))
    assert found(posted="week") == {"new", "undated new"}


def test_unknown_posted_value_is_ignored(found, seed_job):
    seed_job(title="A", posted_at=_ago(13))
    assert found(posted="yesteryear") == {"A"}


def test_all_filters_together(found, seed_job):
    match = dict(source_id="lever", location="Pune, India", work_type="Hybrid", experience_level="Senior")
    seed_job(title="yes", **match)
    seed_job(title="other place", **{**match, "location": "Berlin, Germany"})
    seed_job(title="too old", **match, posted_at=_ago(9))
    seed_job(title="other type", **{**match, "work_type": "Remote"})
    assert found(source="lever|ashby", location="Remote|Pune, India", type="Hybrid",
                 experience="Senior", posted="week") == {"yes"}


def test_expired_jobs_are_hidden(found, seed_job):
    seed_job(title="live")
    seed_job(title="gone", expired_at=_ago(1))
    assert found() == {"live"}


def test_filter_text_cannot_change_the_query(found, seed_job):
    seed_job(title="A")
    evil = "x'); delete from public.jobs; --"
    for name in ("source", "location", "type", "experience", "posted", "skills", "sort"):
        found(**{name: evil})
    assert found() == {"A"}
