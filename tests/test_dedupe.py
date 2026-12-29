"""Regression guards for maintenance/dedupe_jobs.py (C-03).

canonical_fingerprint is normalized(company + title + location). It carries
no notion of *which posting* a row is, so grouping on it alone treated
genuinely distinct requisitions as duplicates:

  A large employer routinely has several open roles with the same title in
  the same location — different teams, different reqs, different apply URLs.
  On one board those are separate jobs with separate source_job_ids. The old
  grouping deleted all but one of them, every night, re-deleting them after
  each ingestion re-added them.

Dedup is now cross-source only: a group must span 2+ sources, and only rows
from the losing sources are removed.
"""
import psycopg

from config.settings import settings
from ingestion.processing.storage import _canonical_fingerprint
from maintenance.dedupe_jobs import dedupe


def _add(pg, source, source_job_id, title="Software Engineer"):
    return pg.execute(
        """
        insert into public.jobs (source_id, source_job_id, canonical_fingerprint, title, company,
                                 location, apply_url, work_type, experience_level)
        values (%s, %s, %s, %s, 'Acme', 'Bengaluru, India', 'u', 'Remote', 'Senior')
        returning id
        """,
        (source, source_job_id, _canonical_fingerprint("Acme", title, "Bengaluru, India"), title),
    ).fetchone()["id"]


def _left(pg):
    return {r["source_job_id"] for r in pg.execute("select source_job_id from public.jobs")}


def _dedupe(pg, **kwargs):
    """dedupe() gets plain-tuple rows in production, so give it the same here."""
    with psycopg.connect(settings.database_url) as conn:
        return dedupe(conn, **kwargs)


def test_distinct_requisitions_from_one_source_are_never_deleted(pg):
    """Three separate Greenhouse reqs, same title/location — all must survive."""
    for i in range(3):
        _add(pg, "greenhouse", f"gh_{i}")
    assert _dedupe(pg) == (0, 0)
    assert len(_left(pg)) == 3


def test_same_job_on_two_sources_collapses_to_the_preferred_source(pg):
    """Greenhouse outranks Ashby, so the Ashby copy goes."""
    _add(pg, "ashby", "ash_1")
    _add(pg, "greenhouse", "gh_1")
    assert _dedupe(pg) == (1, 1)
    assert _left(pg) == {"gh_1"}


def test_cross_source_dedup_keeps_all_rows_of_the_winning_source(pg):
    """Two distinct Greenhouse reqs plus one Ashby duplicate: only Ashby goes."""
    _add(pg, "greenhouse", "gh_1")
    _add(pg, "greenhouse", "gh_2")
    _add(pg, "ashby", "ash_1")
    assert _dedupe(pg) == (1, 1)
    assert _left(pg) == {"gh_1", "gh_2"}


def test_different_jobs_are_left_alone(pg):
    _add(pg, "greenhouse", "gh_1", title="Engineer")
    _add(pg, "ashby", "ash_1", title="Designer")
    assert _dedupe(pg) == (0, 0)
    assert len(_left(pg)) == 2


def test_a_saved_copy_is_never_deleted(pg):
    _add(pg, "greenhouse", "gh_1")
    saved = _add(pg, "adzuna", "adz_1")
    user = pg.execute(
        "insert into auth.users (id, email) values (gen_random_uuid(), 'a@example.com') returning id"
    ).fetchone()["id"]
    pg.execute("insert into public.saved_jobs (user_id, job_id) values (%s, %s)", (user, saved))
    assert _dedupe(pg) == (1, 0)
    assert _left(pg) == {"gh_1", "adz_1"}


def test_a_save_during_the_run_does_not_stop_the_other_deletions(pg, save_during):
    """It used to fail with ForeignKeyViolation, which undid every deletion."""
    _add(pg, "greenhouse", "gh_1")
    saved = _add(pg, "adzuna", "adz_saved")
    _add(pg, "adzuna", "adz_other")
    assert save_during(saved, lambda: _dedupe(pg)) == (1, 1)
    assert _left(pg) == {"gh_1", "adz_saved"}


def test_dry_run_reports_without_deleting(pg):
    _add(pg, "greenhouse", "gh_1")
    _add(pg, "ashby", "ash_1")
    assert _dedupe(pg, dry_run=True) == (1, 0)
    assert len(_left(pg)) == 2
