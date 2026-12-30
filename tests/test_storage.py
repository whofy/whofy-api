"""
Tests for save_jobs() and ensure_indexes() in ingestion/processing/storage.py.

Guards:
  - Upsert dedup: re-scraping same (source, source_job_id) updates, doesn't duplicate
  - added_at set exactly once via $setOnInsert (never overwritten)
  - Fingerprint computed correctly
  - Location normalized before save
  - Too-old jobs filtered out at save time
  - lang_checked forced to True on accepted jobs
  - Schema-invalid jobs counted (F-19 partial regression guard)
  - Source cap truncates to newest N when exceeded
  - ensure_indexes creates the saved_jobs unique index (F-07)
"""

import time
from datetime import datetime, timezone, timedelta

from ingestion.processing.retention import RETENTION_DAYS
from ingestion.processing.storage import (
    save_jobs,
    cleanup_old_data,
    get_collection_stats,
    _canonical_fingerprint,
)


def _job_dict(**overrides):
    """Minimal valid job payload accepted by save_jobs → Job model."""
    now = datetime.now(timezone.utc)
    base = {
        "source": "greenhouse",
        "source_job_id": "abc123",
        "title": "Software Engineer",
        "company": "TestCo",
        "location": "Bengaluru, India",
        "apply_url": "https://example.com/apply",
        "posted_at": now,
        "description": "Great role for Python + React developers.",
        "required_skills": ["Python", "React"],
        "work_type": "Remote",
        "experience_level": "Senior",
        "lang_checked": True,
    }
    base.update(overrides)
    return base


def _count(pg):
    return pg.execute("select count(*) as n from public.jobs").fetchone()["n"]


def _one(pg):
    return pg.execute("select * from public.jobs").fetchone()


# ─────────────────────────────────────────────────────────────
# Insert / re-scrape behavior
# ─────────────────────────────────────────────────────────────

def test_save_jobs_inserts_new_job(pg):
    result = save_jobs([_job_dict()], source="greenhouse")
    assert result["upserted"] == 1
    assert _count(pg) == 1


def test_save_jobs_rescrape_updates_not_duplicates(pg):
    """Re-scraping the same (source, source_job_id) must update in place, not insert a duplicate."""
    save_jobs([_job_dict()], source="greenhouse")
    result = save_jobs([_job_dict(title="Updated Title")], source="greenhouse")
    assert result["upserted"] == 0
    assert _count(pg) == 1
    doc = _one(pg)
    assert doc["title"] == "Updated Title"


def test_save_jobs_added_at_never_overwritten(pg):
    """
    added_at is set on the first insert and MUST NOT
    change on subsequent re-scrapes, even though other fields update.
    """
    save_jobs([_job_dict()], source="greenhouse")
    original_added_at = _one(pg)["added_at"]

    time.sleep(0.02)
    save_jobs([_job_dict(title="Updated Again")], source="greenhouse")
    doc = _one(pg)

    assert doc["added_at"] == original_added_at
    assert doc["last_seen_at"] >= original_added_at


# ─────────────────────────────────────────────────────────────
# Derived / normalized fields
# ─────────────────────────────────────────────────────────────

def test_canonical_fingerprint_matches_the_same_job_written_differently():
    a = _canonical_fingerprint("Acme Inc.", "Software Engineer", "Berlin, Germany")
    b = _canonical_fingerprint("ACME", "software-engineer", "Berlin Germany")
    assert a == b
    assert a != _canonical_fingerprint("Acme", "Data Engineer", "Berlin, Germany")


def test_canonical_fingerprint_is_empty_when_a_part_has_no_usable_letters():
    """Otherwise every such job at a company would look like the same job."""
    assert _canonical_fingerprint("Acme", "開発者", "Tokyo, Japan") is None


def test_save_jobs_normalizes_location(pg):
    """Raw locations get canonicalized (city + country map lookups) before save."""
    save_jobs([_job_dict(location="bengaluru, in")], source="greenhouse")
    doc = _one(pg)
    assert "India" in doc["location"]


# ─────────────────────────────────────────────────────────────
# Filters / rejection paths
# ─────────────────────────────────────────────────────────────

def test_save_jobs_skips_too_old(pg):
    """Jobs whose posted_at is older than RETENTION_DAYS should be filtered at save time."""
    old = datetime.now(timezone.utc) - timedelta(days=40)
    result = save_jobs([_job_dict(posted_at=old)], source="greenhouse")
    assert result["too_old_skipped"] == 1
    assert _count(pg) == 0


def test_old_job_goes_even_when_the_company_still_lists_it(pg):
    """Seen in today's run, but posted too long ago. The day before the limit it stays."""
    _add(pg, "still listed, too old", posted_days=RETENTION_DAYS + 1)
    _add(pg, "still listed, in time", posted_days=RETENTION_DAYS - 1)
    assert cleanup_old_data()["deleted"] == 1
    assert _one(pg)["source_job_id"] == "still listed, in time"


def test_save_jobs_counts_schema_rejected(pg):
    """
    Jobs failing Pydantic validation get counted, not silently dropped.
    F-19 partial guard — counter exists (full observability is a P2 open item).
    """
    invalid = _job_dict()
    del invalid["title"]  # required field
    result = save_jobs([invalid], source="greenhouse")
    assert result["schema_rejected"] == 1
    assert _count(pg) == 0


def test_save_jobs_logs_rejection_payload(pg):
    """
    F-19 full: rejected jobs get written to ingestion_rejections with the
    raw payload, error type, and error message so failures are debuggable.
    """
    invalid = _job_dict(source_job_id="reject_xyz")
    del invalid["title"]
    save_jobs([invalid], source="greenhouse")

    rejections = pg.execute("select * from public.ingestion_rejections").fetchall()
    assert len(rejections) == 1
    r = rejections[0]
    assert r["source_id"] == "greenhouse"
    assert r["source_job_id"] == "reject_xyz"
    assert r["company"] == "TestCo"
    assert r["error_type"] == "ValidationError"
    assert "title" in r["error_message"].lower()
    assert r["raw_payload"]["source_job_id"] == "reject_xyz"
    assert r["rejected_at"] is not None


def test_save_jobs_no_rejection_written_when_all_valid(pg):
    """Happy path: no rejections collection writes when every job validates."""
    save_jobs([_job_dict()], source="greenhouse")
    assert not pg.execute("select 1 from public.ingestion_rejections").fetchall()


def test_one_bad_job_does_not_stop_the_others(pg):
    bad = _job_dict(source_job_id="bad", work_type="On the moon")
    result = save_jobs([bad, _job_dict(source_job_id="good")], source="greenhouse")
    assert (result["schema_rejected"], result["upserted"]) == (1, 1)


def test_same_job_twice_in_one_batch_is_saved_once(pg):
    """Postgres rejects a batch that touches the same row twice."""
    result = save_jobs([_job_dict(), _job_dict(title="Later copy")], source="greenhouse")
    assert result["upserted"] == 1
    assert _one(pg)["title"] == "Later copy"


def test_characters_postgres_rejects_are_cleaned(pg):
    """A NUL byte or half an emoji in one job must not fail its whole batch."""
    result = save_jobs([_job_dict(title="Dev\x00Ops", description="ok \ud83d")], source="greenhouse")
    assert result["upserted"] == 1
    assert _one(pg)["title"] == "DevOps"


def test_rejected_payload_with_bad_characters_is_still_logged(pg):
    bad = _job_dict(title=None, company="A\x00B", when=datetime.now(timezone.utc))
    save_jobs([bad], source="greenhouse")
    assert pg.execute("select company from public.ingestion_rejections").fetchone()["company"] == "AB"


def test_more_jobs_than_one_batch(pg):
    jobs = [_job_dict(source_job_id=f"j_{i}") for i in range(2300)]
    assert save_jobs(jobs, source="greenhouse")["upserted"] == 2300
    again = save_jobs([_job_dict(source_job_id=f"j_{i}") for i in range(2300)], source="greenhouse")
    assert (again["upserted"], again["modified"]) == (0, 2300)
    assert get_collection_stats() == {"total_jobs": 2300, "per_source": {"greenhouse": 2300}}


def test_expired_job_becomes_live_when_listed_again(pg):
    save_jobs([_job_dict()], source="greenhouse")
    pg.execute("update public.jobs set expired_at = now()")
    save_jobs([_job_dict()], source="greenhouse")
    assert _one(pg)["expired_at"] is None


def test_save_jobs_caps_at_source_cap(pg):
    """When jobs > cap, batch is truncated to cap (keeping newest by posted_at)."""
    now = datetime.now(timezone.utc)
    jobs = [
        _job_dict(source_job_id=f"j_{i}", posted_at=now - timedelta(days=i))
        for i in range(10)
    ]
    result = save_jobs(jobs, source="greenhouse", cap=5)
    assert result["capped"] is True
    assert _count(pg) == 5


# ─────────────────────────────────────────────────────────────
# Cleanup
# ─────────────────────────────────────────────────────────────

def _add(pg, name, last_seen_days=0, posted_days=0):
    return pg.execute(
        """
        insert into public.jobs (source_id, source_job_id, title, company, location, apply_url,
                                 work_type, experience_level, added_at, last_seen_at, posted_at)
        values ('greenhouse', %s, 't', 'c', 'l', 'u', 'Remote', 'Senior', now() - interval '40 days',
                now() - make_interval(days => %s), now() - make_interval(days => %s))
        returning id
        """,
        (name, last_seen_days, posted_days),
    ).fetchone()["id"]


def test_cleanup_deletes_old_jobs_and_keeps_fresh_ones(pg):
    """Age is judged by last_seen_at and posted_at, never by added_at."""
    _add(pg, "not seen lately", last_seen_days=RETENTION_DAYS + 1)
    _add(pg, "posted long ago", posted_days=RETENTION_DAYS + 1)
    _add(pg, "fresh")
    assert cleanup_old_data()["deleted"] == 2
    assert _one(pg)["source_job_id"] == "fresh"


def test_cleanup_keeps_a_saved_job_and_marks_it_expired(pg):
    job_id = _add(pg, "old but saved", last_seen_days=RETENTION_DAYS + 1)
    user = pg.execute(
        "insert into auth.users (id, email) values (gen_random_uuid(), 'a@example.com') returning id"
    ).fetchone()["id"]
    pg.execute("insert into public.saved_jobs (user_id, job_id) values (%s, %s)", (user, job_id))

    cleaned = cleanup_old_data()
    assert (cleaned["expired"], cleaned["deleted"]) == (1, 0)
    assert _one(pg)["expired_at"] is not None


def test_cleanup_marks_a_job_that_is_saved_while_it_runs(pg, save_during):
    job_id = _add(pg, "saved right now", last_seen_days=RETENTION_DAYS + 1)
    cleaned = save_during(job_id, cleanup_old_data)
    assert (cleaned["expired"], cleaned["deleted"]) == (1, 0)
    assert _one(pg)["expired_at"] is not None
