"""Tests for resume matching (/api/matches?skills=) and the search box."""
from datetime import datetime, timedelta, timezone

import pytest

from fetch_api.job_search import search_words, split_skills


@pytest.fixture
def match(client):
    def _match(skills, **params):
        body = client.get("/api/matches", params={"skills": skills, **params}).json()
        return [(j["title"], j["matchedSkills"]) for j in body["jobs"]]
    return _match


@pytest.fixture
def search(client):
    def _search(q, **params):
        response = client.get("/api/search", params={"q": q, **params})
        assert response.status_code == 200
        return [j["title"] for j in response.json()["jobs"]]
    return _search


# ── Resume matching ──────────────────────────────────────────────────────────

def test_most_matching_skills_come_first(match, seed_job):
    seed_job(title="one", required_skills=["Python"])
    seed_job(title="three", required_skills=["Python", "React", "AWS", "Kafka"])
    seed_job(title="two", required_skills=["React", "Python"])
    seed_job(title="none", required_skills=["Java"])
    assert match("python,React,AWS") == [
        ("three", ["Python", "React", "AWS"]),
        ("two", ["Python", "React"]),
        ("one", ["Python"]),
    ]


def test_parts_of_words_do_not_match(match, seed_job):
    """The old matching found Git in "digital" and Java in "JavaScript"."""
    seed_job(title="JavaScript Developer", required_skills=["JavaScript"],
             description="Digital products in JavaScript, with a quick reaction time.")
    assert match("Java,Git,React") == []


def test_skill_names_are_translated_to_ours():
    assert split_skills(["react", "Microsoft Azure", "AWS Bedrock", "c", "c++", "GO"]) == (
        ["React", "Azure", "AWS", "Bedrock", "C", "C++", "Go"], [],
    )


def test_a_skill_we_do_not_track_is_found_in_the_job_text(match, seed_job):
    seed_job(title="yes", required_skills=[], description="Build servers with FastMCP.")
    seed_job(title="part of a word", required_skills=[], description="Uses FastMCPX.")
    seed_job(title="both", required_skills=["Python"], description="Python and fastmcp")
    assert match("Python,FastMCP") == [("both", ["Python", "FastMCP"]), ("yes", ["FastMCP"])]


def test_matching_respects_filters_and_pages(client, seed_job):
    for i in range(5):
        seed_job(title=f"j{i}", required_skills=["Python"], location="Pune, India")
    seed_job(title="elsewhere", required_skills=["Python"], location="Berlin, Germany")
    seen = []
    for skip in (0, 2, 4):
        body = client.get("/api/matches", params={
            "skills": "Python", "location": "Pune, India", "limit": 2, "skip": skip}).json()
        assert body["total"] == 5
        seen += [j["title"] for j in body["jobs"]]
    assert sorted(seen) == ["j0", "j1", "j2", "j3", "j4"]


def test_page_past_the_end_still_reports_the_total(client, seed_job):
    seed_job(required_skills=["Python"])
    body = client.get("/api/matches?skills=Python&skip=50").json()
    assert (body["jobs"], body["total"]) == ([], 1)


def test_company_sort_applies_to_matches(match, seed_job):
    seed_job(title="z", company="Zed", required_skills=["Python", "React"])
    seed_job(title="a", company="Acme", required_skills=["Python"])
    assert [t for t, _ in match("Python,React", sort="company")] == ["a", "z"]


@pytest.mark.parametrize("skills", ["%", "%s", "(", "a\\", "[", "*", "C++,(,)", "x" * 5000, "\x00a", "🙂"])
def test_strange_skills_do_not_break_matching(client, seed_job, skills):
    seed_job()
    assert client.get("/api/matches", params={"skills": skills}).status_code == 200


def test_skills_are_listed_under_the_description_once(client, seed_job):
    job_id = seed_job(description="Do things.", required_skills=["Python", "React"])
    assert client.get(f"/api/jobs/{job_id}").json()["description"] == (
        "Do things.\n\nRequired skills:\n• Python\n• React"
    )


def test_job_without_a_description(client, seed_job):
    job_id = seed_job(description=None, required_skills=[])
    assert client.get(f"/api/jobs/{job_id}").json()["description"] == ""


# ── Search box ───────────────────────────────────────────────────────────────

def test_title_matches_rank_above_skill_matches(search, seed_job):
    seed_job(title="Backend Engineer", required_skills=["React"])
    seed_job(title="React Developer", required_skills=[])
    seed_job(title="Accountant", required_skills=[], description="Works with react developers")
    assert search("react") == ["React Developer", "Backend Engineer"]


def test_word_forms_match(search, seed_job):
    seed_job(title="Senior Developers")
    assert search("developer") == ["Senior Developers"]


def test_c_cpp_and_csharp_are_different(search, seed_job):
    seed_job(title="C++ Engineer", required_skills=["C++"])
    seed_job(title="C# Engineer", required_skills=["C#"])
    seed_job(title="Firmware", required_skills=["C"])
    seed_job(title="Web", required_skills=[".NET"])
    assert search("c++") == ["C++ Engineer"]
    assert search("c#") == ["C# Engineer"]
    assert search("c language") == ["Firmware"]
    assert search(".net") == ["Web"]


def test_long_searches_need_most_words(search, seed_job):
    seed_job(title="Senior Python Engineer", required_skills=[])
    seed_job(title="Senior Designer", required_skills=[])
    assert search("senior python engineer") == ["Senior Python Engineer"]


def test_long_search_falls_back_to_any_word_on_every_page(client, seed_job):
    for i in range(3):
        seed_job(title=f"Welder {i}", required_skills=[])
    for skip in (0, 2):
        body = client.get("/api/search", params={"q": "welder zzz yyy xxx", "limit": 2, "skip": skip}).json()
        assert body["total"] == 3
    assert len(body["jobs"]) == 1


def test_search_respects_filters_and_sort(search, seed_job):
    now = datetime.now(timezone.utc)
    seed_job(title="React A", company="Zed", posted_at=now)
    seed_job(title="React B", company="Acme", posted_at=now - timedelta(days=2))
    seed_job(title="React C", work_type="On-site")
    assert search("react", type="Remote", sort="newest") == ["React A", "React B"]
    assert search("react", type="Remote", sort="company") == ["React B", "React A"]


@pytest.mark.parametrize("q", ["the of", "...", "''", "a:b & !c |", "%s %(x)s", "\\\\", "c++ c# .net c", "💥💥", "node.js ci/cd"])
def test_strange_searches_do_not_break(client, seed_job, q):
    seed_job()
    assert client.get("/api/search", params={"q": q}).status_code == 200


def test_search_words():
    assert search_words("The Node.js, C++ and .NET engineer. engineer") == ["node.js", "c++", ".net", "engineer"]
