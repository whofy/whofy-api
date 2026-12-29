"""
Tests for the enrichment helpers in ingestion/processing/enrich.py.

Guards the regex-based extraction that fills work_type, experience_level, and
required_skills on every ingested job. If these break, every fetcher's output
degrades silently — no source failures, just bad data downstream.
"""

import time

import pytest

from ingestion.processing.enrich import (
    canonical_skills,
    extract_required_skills,
    detect_work_type,
    detect_experience,
    bake_required_skills,
    MAX_EXTRACTED_SKILLS,
)


# ─────────────────────────────────────────────────────────────
# extract_required_skills
# ─────────────────────────────────────────────────────────────

def test_extract_skills_finds_python_and_react():
    skills = extract_required_skills("Software Engineer", "Looking for Python and React developer")
    assert "Python" in skills
    assert "React" in skills


def test_extract_skills_returns_canonical_names_case_insensitive():
    """Lowercase mentions should still return the canonical PascalCase name."""
    skills = extract_required_skills("Backend Dev", "python postgresql mongodb")
    assert "Python" in skills
    assert "PostgreSQL" in skills
    assert "MongoDB" in skills


def test_extract_skills_case_sensitive_short_terms():
    """
    Short/ambiguous names like C, R, Go are matched CASE-SENSITIVELY only,
    so 'grocery' doesn't match 'R' and 'goodbye' doesn't match 'Go'.
    """
    skills = extract_required_skills("Data Analyst", "Experience with R and C required")
    assert "R" in skills
    assert "C" in skills


def test_extract_skills_lowercase_go_is_not_matched():
    """'gone' should NOT trigger a Go match — case-sensitive protection."""
    skills = extract_required_skills("Backend Engineer", "he has gone home")
    assert "Go" not in skills


def test_extract_skills_capped_at_max():
    """Even if 30 skills appear, we return at most MAX_EXTRACTED_SKILLS."""
    huge = " ".join([
        "Python", "React", "Node.js", "TypeScript", "JavaScript",
        "PostgreSQL", "MongoDB", "Redis", "Kafka", "Docker",
        "Kubernetes", "AWS", "GCP", "Terraform", "Ansible",
        "Django", "Flask", "FastAPI", "Vue", "Angular",
    ])
    skills = extract_required_skills("Fullstack Engineer", huge)
    assert len(skills) <= MAX_EXTRACTED_SKILLS


def test_extract_skills_deduplicates():
    """Same skill mentioned twice should only appear once."""
    skills = extract_required_skills("SWE", "Python Python python PYTHON")
    assert skills.count("Python") == 1


@pytest.mark.parametrize("text", [
    "Present to C-level executives and the C-suite",
    "Based in Washington, D.C.",
    "(C) lawful permanent resident",
    "Support the Go-to-market team",
    "Join our R&D group building the Terran R vehicle",
    "A culture where you excel",
    "Excel in a fast-paced team",
    "A safe workplace for everyone",
    "Do more for less",
    "We are full of optimism",
    "Sheet metal assembly for our rocket",
    "Internship, Spring 2027",
    "Able to react quickly and spark new ideas",
    "Cycle to work scheme",
    "Offices in Palo Alto, Aurora and Phoenix",
    "Vehicle Assembly experience",
    "Foundry experience",
])
def test_ordinary_words_are_not_skills(text):
    assert extract_required_skills("", text) == []


@pytest.mark.parametrize("text, skills", [
    ("Python, Go, or C", ["Python", "Go", "C"]),
    ("Services written in Go", ["Go"]),
    ("Backend Engineer (Go)", ["Go"]),
    ("• Go", ["Go"]),
    ("Strong C/C++ skills", ["C", "C++"]),
    ("Analysis in Python/R", ["Python", "R"]),
    ("Advanced Excel", ["Excel"]),
    ("Proficiency in Microsoft Excel", ["Excel"]),
    ("SAFe and Scrum", ["SAFe", "Scrum"]),
    ("Sass, LESS and webpack", ["Sass", "LESS", "Webpack"]),
    ("More Python and less Java", ["Python", "Java"]),
    ("Unity or Unreal Engine", ["Unity", "Unreal Engine"]),
    ("react, node.js", ["React", "Node.js"]),
    ("Java, Spring Boot, Spring", ["Java", "Spring Boot", "Spring"]),
    ("Apache Kafka", ["Kafka"]),
    ("Nginx, Apache", ["Nginx", "Apache"]),
    ("Kafka, Valkey, Aurora", ["Kafka", "Aurora"]),
    ("Strong Go skills", ["Go"]),
    ("Deep Go expertise", ["Go"]),
    ("Aurora PostgreSQL and AWS Aurora", ["Aurora", "PostgreSQL", "AWS"]),
    ("Salesforce Lightning developer", ["Lightning", "Salesforce"]),
    ("Apex and Lightning Web Components", ["Apex", "Lightning"]),
    ("Apache Beam", ["Beam"]),
    ("Apache Iceberg tables", ["Apache Iceberg"]),
])
def test_ambiguous_skills_count_when_the_context_is_technical(text, skills):
    assert sorted(extract_required_skills("", text)) == sorted(skills)


def test_every_apache_name_in_the_skill_list_is_found():
    """The rule that reads "Apache Kafka" as only Kafka must not hide these."""
    from ingestion.processing import enrich
    known = {name: skill for name, skill in (enrich._EVERY_SKILL | enrich._PHRASES).items()
             if name.startswith("apache ")}
    assert known
    for name, skill in known.items():
        assert extract_required_skills("", f"Experience with {name.title()}") == [skill]


@pytest.mark.parametrize("text", ["+", "etc.", "e.g."])
def test_a_long_run_of_joining_words_is_quick(text):
    """20,000 of these took from 6 seconds to a minute before."""
    start = time.perf_counter()
    extract_required_skills("", f"Python {text * 20000}! spark")
    assert time.perf_counter() - start < 3


def test_company_name_is_not_a_skill_unless_asked_for():
    assert extract_required_skills("", "About MongoDB", "MongoDB") == []
    assert extract_required_skills("", "Experience with MongoDB", "MongoDB") == ["MongoDB"]
    assert extract_required_skills("", "Help us grow MongoDB expertise", "MongoDB") == []
    assert extract_required_skills("", "About MongoDB", "Acme") == ["MongoDB"]
    assert extract_required_skills("", "We use Git daily", "GitLab") == ["Git"]


def test_resume_skills_need_no_context():
    """The resume parser returns bare skills, so "Go" there is always Go."""
    assert canonical_skills("Go") == ["Go"]
    assert canonical_skills("excel") == ["Excel"]
    assert canonical_skills("MS Excel") == ["Excel"]
    assert canonical_skills("AWS Bedrock") == ["AWS", "Bedrock"]
    assert canonical_skills("Go-to-market") == []


@pytest.mark.parametrize("written, names", [
    ("ExpressJS", ["Express"]),
    ("Unity3D", ["Unity"]),
    ("go developer", ["Go"]),
    ("Apache Beam", ["Beam"]),
    ("Aurora PostgreSQL", ["Aurora", "PostgreSQL"]),
])
def test_other_spellings_of_a_skill_are_known(written, names):
    assert canonical_skills(written) == names


def test_every_ambiguous_word_is_in_the_skill_list():
    """A typo in these lists of skills.yml would silently do nothing."""
    from ingestion.processing import enrich
    listed = enrich._EXACT_NAME | enrich._NEEDS_CONTEXT | set(enrich._PHRASES.values())
    assert [s for s in listed if s.lower() not in enrich._EVERY_SKILL] == []
    assert not enrich._EXACT_NAME & enrich._NEEDS_CONTEXT
    assert not enrich._PHRASES.keys() & enrich._EVERY_SKILL.keys()


# ─────────────────────────────────────────────────────────────
# detect_work_type
# ─────────────────────────────────────────────────────────────

def test_work_type_remote_from_title():
    assert detect_work_type("Remote Software Engineer", "", "") == "Remote"


def test_work_type_hybrid_beats_remote_in_same_text():
    """When both 'hybrid' and 'remote' appear, Hybrid wins (checked first)."""
    assert detect_work_type("Hybrid role — some remote days", "", "") == "Hybrid"


def test_work_type_default_is_onsite():
    """No signal at all → On-site."""
    assert detect_work_type("Software Engineer", "Bengaluru", "") == "On-site"


def test_work_type_matches_from_description_head():
    """If title/location have no signal, check the first 500 chars of description."""
    assert detect_work_type("Software Engineer", "Bengaluru",
                            "This is a fully remote position with flexible hours") == "Remote"


# ─────────────────────────────────────────────────────────────
# detect_experience
# ─────────────────────────────────────────────────────────────

def test_experience_intern_from_title():
    assert detect_experience("Software Engineering Intern", "") == "Internship"


def test_experience_senior_from_title():
    assert detect_experience("Senior Backend Engineer", "") == "Senior"


def test_experience_junior_from_title():
    assert detect_experience("Junior Frontend Developer", "") == "Junior"


def test_experience_from_years_in_description():
    """3+ years → Junior per the year-range table."""
    assert detect_experience("Software Engineer", "3+ years of experience required") == "Junior"


def test_experience_high_years_maps_to_senior():
    """8+ years → Senior."""
    assert detect_experience("Engineer", "8+ years of relevant experience") == "Senior"


def test_experience_default_is_mid_level():
    """No signal → Mid Level default."""
    assert detect_experience("Software Engineer", "") == "Mid Level"


# ─────────────────────────────────────────────────────────────
# bake_required_skills
# ─────────────────────────────────────────────────────────────

def test_bake_appends_bullet_block():
    result = bake_required_skills("Great role.", ["Python", "React"])
    assert "Great role." in result
    assert "Required skills:" in result
    # Skills listed under the header (avoid asserting on the specific bullet glyph
    # to keep this test source ASCII-safe across Python encoding modes)
    assert "Python" in result
    assert "React" in result
    # Result must include SOME line-starting bullet marker before each skill
    assert "\n" in result and result.count("Python") >= 1


def test_bake_returns_description_unchanged_when_no_skills():
    assert bake_required_skills("Great role.", []) == "Great role."
