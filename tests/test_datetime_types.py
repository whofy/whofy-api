"""Dates must reach Postgres as real UTC timestamps, whatever shape a source
sends them in. Cleanup deletes jobs by comparing these dates, so a wrong one
means deleting live jobs or keeping dead ones."""
from datetime import datetime, timezone, timedelta

import pytest

from ingestion.processing.storage import save_jobs


def _count(pg):
    return pg.execute("select count(*) as n from public.jobs").fetchone()["n"]


def _one(pg):
    return pg.execute("select * from public.jobs").fetchone()


def _fresh_raw_job(source="greenhouse", source_job_id="gh_1"):
    """A raw job dict, exactly the shape a fetcher produces before enrichment."""
    return {
        "source": source,
        "source_job_id": source_job_id,
        "title": "Software Engineer",
        "company": "Acme Corp",
        "location": "Remote",
        "apply_url": "https://example.com/1",
        "description": "Backend role using Python and Postgres.",
        # Fields normally populated by enrich, provided here so schema validation passes.
        "required_skills": ["Python", "PostgreSQL"],
        "work_type": "Remote",
        "experience_level": "Senior",
        "lang_checked": True,
        "posted_at": datetime.now(timezone.utc) - timedelta(days=1),
    }


def test_last_seen_at_stored_as_datetime(pg):
    save_jobs([_fresh_raw_job()], source="greenhouse")
    assert isinstance(_one(pg)["last_seen_at"], datetime)


@pytest.mark.parametrize("shape", [
    lambda d: d,
    lambda d: d.replace(tzinfo=None),
    lambda d: d.isoformat(),
    lambda d: d.replace(tzinfo=None).isoformat(),
    lambda d: d.astimezone(timezone(timedelta(hours=5, minutes=30))),
])
def test_posted_at_is_the_same_moment_in_every_shape(pg, shape):
    """A date without a timezone means UTC, even on a server in India."""
    moment = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=1)
    save_jobs([{**_fresh_raw_job(), "posted_at": shape(moment)}], source="greenhouse")
    assert _one(pg)["posted_at"] == moment


def test_added_at_stored_as_datetime(pg):
    save_jobs([_fresh_raw_job()], source="greenhouse")

    doc = _one(pg)
    assert isinstance(doc["added_at"], datetime), (
        f"added_at must be datetime, got {type(doc['added_at']).__name__}"
    )


def test_repeated_save_updates_last_seen_but_preserves_added(pg):
    """Second sighting of the same job should refresh last_seen_at but
    NOT overwrite added_at — and both must stay datetime-typed through
    the update path, not only the initial insert."""
    save_jobs([_fresh_raw_job()], source="greenhouse")
    first = _one(pg)
    original_added_at = first["added_at"]

    # Same source + source_job_id → upsert path (matches on the unique
    # (source, source_job_id) index rather than inserting a new row).
    save_jobs([_fresh_raw_job()], source="greenhouse")
    second = _one(pg)

    assert _count(pg) == 1, "expected upsert, got a duplicate row"
    assert second["added_at"] == original_added_at, "added_at must not be overwritten on re-save"
    assert isinstance(second["added_at"], datetime), "added_at drifted to non-datetime on update"
    assert isinstance(second["last_seen_at"], datetime), "last_seen_at drifted to non-datetime on update"
    assert second["last_seen_at"] >= original_added_at
