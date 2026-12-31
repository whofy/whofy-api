"""
Tests for process_single_job() and process_jobs_batch() in
ingestion/processing/pipeline.py — the shared enrichment/filter pipeline that
every API-based fetcher hands off to.

Guards:
  - Tech filter rejects non-tech jobs with filtered_reason='tech'
  - Language filter rejects non-English jobs with filtered_reason='lang'
  - Enrichment populates required_skills / work_type / experience_level
  - Explicit provider-supplied work_type/experience_level is preserved
  - raw_description is stripped after processing (IPC memory saving)
  - process_jobs_batch counts filters correctly and handles the empty-input case
  - Small-batch (< 300) path runs synchronously without needing an MP executor
  - A source that saves no jobs raises an error, so the daily run shows it as failed
"""

from datetime import datetime, timezone

import pytest

from ingestion.processing.pipeline import clean_and_save, process_single_job, process_jobs_batch

# Jobs without a posting date are dropped, so every job here needs one.
TODAY = datetime.now(timezone.utc)


# ─────────────────────────────────────────────────────────────
# process_single_job — filter paths
# ─────────────────────────────────────────────────────────────

def test_process_single_job_rejects_non_tech():
    """A non-tech title should get marked filtered_reason='tech' and NOT be enriched."""
    job = {
        "title": "Registered Nurse",
        "raw_description": "<p>Provide patient care in our hospital ward.</p>",
        "location": "Bengaluru, India", "posted_at": TODAY,
    }
    result = process_single_job(job)
    assert result["filtered_reason"] == "tech"
    assert "required_skills" not in result


@pytest.mark.parametrize("missing", [{}, {"posted_at": None}, {"posted_at": ""}])
def test_job_without_a_posting_date_is_dropped(missing):
    """We could not tell when its 30 days are over, so it would stay for ever."""
    job = {"title": "Backend Engineer", "raw_description": "<p>Python and Django.</p>", **missing}
    result = process_jobs_batch([job])
    assert result["accepted"] == []
    assert result["no_date_filtered"] == 1
    assert result["too_old_filtered"] == 0


def test_process_single_job_rejects_non_english():
    """A Spanish job description should get marked filtered_reason='lang'."""
    job = {
        "title": "Ingeniero de Software",
        "raw_description": (
            "<p>Buscamos un ingeniero de software con experiencia en desarrollo backend "
            "para unirse a nuestro equipo. Se requiere conocimiento sólido de Python.</p>"
        ),
        "location": "Madrid", "posted_at": TODAY,
    }
    result = process_single_job(job)
    assert result["filtered_reason"] == "lang"


# ─────────────────────────────────────────────────────────────
# process_single_job — enrichment path
# ─────────────────────────────────────────────────────────────

def test_process_single_job_enriches_accepted_job():
    """An English tech job should get required_skills, work_type, experience_level filled in."""
    job = {
        "title": "Senior Backend Engineer",
        "raw_description": (
            "<p>We are looking for a senior backend engineer with 8+ years of experience. "
            "You'll work with Python, PostgreSQL, and Docker on our platform team. "
            "This is a fully remote position.</p>"
        ),
        "location": "Bengaluru, India", "posted_at": TODAY,
    }
    result = process_single_job(job)
    assert result["filtered_reason"] is None
    assert "Python" in result["required_skills"]
    assert result["work_type"] == "Remote"
    assert result["experience_level"] == "Senior"


def test_process_single_job_preserves_provider_supplied_work_type():
    """
    If the fetcher already set work_type from source-native data (e.g., Lever's
    workplaceType field), the pipeline must NOT overwrite it with a regex guess.
    """
    job = {
        "title": "Software Engineer",
        "raw_description": "<p>Great role for backend Python developers with cloud experience.</p>",
        "location": "New York", "posted_at": TODAY,
        "work_type": "Hybrid",  # provider-supplied — must survive
    }
    result = process_single_job(job)
    assert result["work_type"] == "Hybrid"


def test_process_single_job_strips_raw_description():
    """raw_description should be removed from output to save memory in IPC transfer."""
    job = {
        "title": "Backend Engineer",
        "raw_description": "<p>Python, Django, AWS. Great backend developer role for our team.</p>",
        "location": "Remote", "posted_at": TODAY,
    }
    result = process_single_job(job)
    assert "raw_description" not in result


# ─────────────────────────────────────────────────────────────
# process_jobs_batch — orchestration
# ─────────────────────────────────────────────────────────────

def test_process_jobs_batch_empty_input_returns_empty_counts():
    result = process_jobs_batch([])
    assert result == {"accepted": [], "tech_filtered": 0, "lang_filtered": 0, "too_old_filtered": 0, "no_date_filtered": 0}


def test_process_jobs_batch_counts_filters_correctly():
    """Batch result must correctly split accepted / tech-filtered / lang-filtered."""
    jobs = [
        # accepted
        {"title": "Backend Engineer", "raw_description": "<p>Python and Django. Great role for a backend developer.</p>", "location": "Remote", "posted_at": TODAY},
        # tech filtered
        {"title": "Registered Nurse", "raw_description": "<p>Patient care.</p>", "location": "Hospital", "posted_at": TODAY},
        # lang filtered
        {"title": "Desarrollador Backend",
         "raw_description": "<p>Buscamos un desarrollador backend con experiencia en Python y bases de datos relacionales.</p>",
         "location": "Madrid", "posted_at": TODAY},
        # accepted
        {"title": "Data Scientist", "raw_description": "<p>Python, SQL, machine learning experience needed for our data science team.</p>", "location": "London", "posted_at": TODAY},
    ]
    result = process_jobs_batch(jobs)
    assert len(result["accepted"]) == 2
    assert result["tech_filtered"] == 1
    assert result["lang_filtered"] == 1
    # filtered_reason should be stripped from accepted jobs
    for job in result["accepted"]:
        assert "filtered_reason" not in job


def test_process_jobs_batch_small_batch_runs_synchronously():
    """
    Batches of < 300 jobs must run synchronously (no MP executor needed).
    Pickling overhead for small batches beats the parallel speedup.
    """
    jobs = [
        {"title": f"Backend Engineer {i}",
         "raw_description": "<p>Python and Django role for backend developers.</p>",
         "location": "Remote", "posted_at": TODAY}
        for i in range(10)
    ]
    # Not passing mp_executor — should still work fine
    result = process_jobs_batch(jobs)
    assert len(result["accepted"]) == 10


# ─────────────────────────────────────────────────────────────
# Company text repeated in every posting
# ─────────────────────────────────────────────────────────────

INTRO = "<p>We are a defense company using computer vision to protect people around the world.</p>"


def _company_jobs(count, extra=lambda i: "", company="Acme"):
    return [
        {"source": "greenhouse", "company": company, "title": f"Software Engineer {i}", "location": "", "posted_at": TODAY,
         "raw_description": f"{INTRO}<ul><li>Team {i} builds software in Python</li>{extra(i)}</ul>"}
        for i in range(count)
    ]


def _skills(jobs):
    return [set(j["required_skills"]) for j in process_jobs_batch(jobs)["accepted"]]


def test_skills_from_a_repeated_company_intro_are_dropped():
    assert _skills(_company_jobs(6)) == [{"Python"}] * 6


def test_skill_stays_when_the_job_itself_asks_for_it():
    jobs = _company_jobs(6, lambda i: "<li>Computer vision research</li>" if i == 0 else "")
    assert _skills(jobs) == [{"Python", "Computer Vision"}] + [{"Python"}] * 5


def test_requirement_shared_by_most_jobs_stays():
    jobs = _company_jobs(6, lambda i: "<li>Production Kubernetes experience</li>" if i < 4 else "")
    assert [("Kubernetes" in s) for s in _skills(jobs)] == [True] * 4 + [False] * 2


@pytest.mark.parametrize("bullet", [
    "Experience with Kubernetes", "3+ years of Kubernetes", "Strong Kubernetes skills",
    "Proficiency in Kubernetes.", "Production Kubernetes experience",
])
def test_requirement_shared_by_every_job_stays(bullet):
    jobs = _company_jobs(6, lambda i: f"<li>{bullet}</li>")
    assert all("Kubernetes" in s for s in _skills(jobs))


def test_other_bullet_in_every_job_is_dropped():
    jobs = _company_jobs(6, lambda i: "<li>Join the company that created Kubernetes</li>")
    assert _skills(jobs) == [{"Python"}] * 6


def test_repeated_tech_stack_stays():
    jobs = _company_jobs(6, lambda i: "<li>Our stack: Kafka, Redis, Docker, Terraform</li>")
    assert all({"Kafka", "Redis", "Docker", "Terraform"} <= s for s in _skills(jobs))


def test_few_jobs_are_not_enough_to_spot_company_text():
    assert _skills(_company_jobs(3)) == [{"Python", "Computer Vision"}] * 3


def test_helper_field_is_not_left_on_the_job():
    assert all("skill_lines" not in j for j in process_jobs_batch(_company_jobs(6))["accepted"])


# ─────────────────────────────────────────────────────────────
# clean_and_save — a source without jobs is a broken source
# ─────────────────────────────────────────────────────────────

def _fake_save(monkeypatch, saves=True):
    def save(jobs, source):
        return {"upserted": len(jobs) if saves else 0, "modified": 0}
    monkeypatch.setattr("ingestion.processing.pipeline.save_jobs", save)


def test_source_that_fetches_nothing_fails(monkeypatch):
    _fake_save(monkeypatch)
    with pytest.raises(RuntimeError, match="0 fetched"):
        clean_and_save([], "greenhouse")


def test_source_whose_date_field_disappeared_fails(monkeypatch):
    _fake_save(monkeypatch)
    jobs = [{**job, "posted_at": None} for job in _company_jobs(3)]
    with pytest.raises(RuntimeError, match="3 fetched, 0 accepted"):
        clean_and_save(jobs, "greenhouse")


def test_source_whose_jobs_are_all_refused_when_saving_fails(monkeypatch):
    _fake_save(monkeypatch, saves=False)
    with pytest.raises(RuntimeError, match="3 accepted"):
        clean_and_save(_company_jobs(3), "greenhouse")


def test_source_with_only_old_jobs_does_not_fail(monkeypatch):
    """Hacker News has one thread a month, so all its jobs get too old together."""
    _fake_save(monkeypatch)
    old = datetime(2020, 1, 1, tzinfo=timezone.utc)
    clean_and_save([{**job, "posted_at": old} for job in _company_jobs(3)], "hackernews")


def test_source_with_jobs_does_not_fail(monkeypatch):
    _fake_save(monkeypatch)
    clean_and_save(_company_jobs(3), "greenhouse")
