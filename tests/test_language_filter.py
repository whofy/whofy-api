"""
Tests for the English-only language filter used by ingestion.

is_non_english() in checks.py is called once per job by the pipeline, which then
sets `lang_checked`. save_jobs only checks jobs without that flag.
"""

import subprocess
import sys

from ingestion.processing.checks import is_non_english
from ingestion.processing.storage import save_jobs


# ─────────────────────────────────────────────────────────────
# is_non_english (title, description) → bool
# ─────────────────────────────────────────────────────────────

def test_english_text_is_not_non_english():
    """A clearly English job description must NOT be flagged as non-English."""
    title = "Senior Software Engineer"
    desc = (
        "We are looking for an experienced backend engineer to join our platform "
        "team. You will design and implement scalable microservices using Python "
        "and PostgreSQL. Strong communication skills and a passion for clean code required."
    )
    assert is_non_english(title, desc) is False


def test_spanish_text_is_non_english():
    title = "Ingeniero de Software"
    desc = (
        "Buscamos un ingeniero de software con experiencia en desarrollo backend "
        "para unirse a nuestro equipo. Se requiere conocimiento sólido de Python "
        "y bases de datos relacionales, así como habilidades de comunicación."
    )
    assert is_non_english(title, desc) is True


def test_german_text_is_non_english():
    title = "Softwareentwickler"
    desc = (
        "Wir suchen einen erfahrenen Softwareentwickler zur Verstärkung unseres "
        "Teams. Sie arbeiten mit modernen Technologien und entwickeln skalierbare "
        "Lösungen für unsere Kunden im Bereich der Cloud-Infrastruktur."
    )
    assert is_non_english(title, desc) is True


def test_language_files_are_loaded_before_the_first_check():
    """Loaded at the first check, two sources starting together got wrong answers.
    Needs a fresh Python: in this one, other tests have already loaded them."""
    code = (
        "import ingestion.processing.checks; from langdetect import detector_factory as d; "
        "assert len(d._factory.get_lang_list()) > 50"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_empty_text_returns_false():
    """No text at all → can't classify → don't reject."""
    assert is_non_english("", "") is False


def test_only_the_start_of_the_description_is_read():
    english = "We are looking for an experienced backend engineer to join our platform team. " * 8
    german = "Wir suchen einen erfahrenen Softwareentwickler zur Verstärkung unseres Teams. " * 50
    assert is_non_english("Software Engineer", english + german) is False


# ─────────────────────────────────────────────────────────────
# save_jobs — respects lang_checked flag
# ─────────────────────────────────────────────────────────────

def _german_job(**extra):
    return {
        "source_job_id": "1", "title": "Softwareentwickler", "company": "TestCo",
        "location": "Berlin, Germany", "apply_url": "https://example.com",
        "description": (
            "Wir suchen einen erfahrenen Softwareentwickler mit fundierten "
            "Kenntnissen in Python und modernen Cloud-Technologien."
        ),
        "required_skills": [], "work_type": "Remote", "experience_level": "Senior",
        **extra,
    }


def test_save_jobs_skips_recheck_when_lang_checked(pg):
    """The pipeline already checked it: language detection is slow, so it runs once."""
    result = save_jobs([_german_job(lang_checked=True)], source="greenhouse")
    assert result["non_english_skipped"] == 0
    assert result["upserted"] == 1


def test_save_jobs_checks_the_language_without_the_flag(pg):
    result = save_jobs([_german_job()], source="greenhouse")
    assert result["non_english_skipped"] == 1
    assert result["upserted"] == 0
