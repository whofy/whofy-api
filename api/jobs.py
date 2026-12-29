"""The endpoints that show jobs on the website.

- /api/matches: jobs for a resume, or all jobs when no skills are given
- /api/search: the search box
- /api/locations and /api/sources: the lists in two of the filters
- /api/jobs/{job_id}: one job (the website does not use this one today)

This file reads the request and prepares the answer. Finding the jobs is done in
api/job_search.py.
"""
import re
import time
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from api.limiter import limiter

from db.postgres import fetch_all, fetch_one
from api import job_search
from api.location_names import clean_location_names
from ingestion.processing.enrich import bake_required_skills
from ingestion.processing.normalize import strip_html

router = APIRouter()

# ── Short memory for the filter lists ──

# Short-TTL in-memory cache for the dropdown endpoints
# (/api/locations, /api/sources). These read every
# job on every call and return data that only changes when ingestion
# runs (once a day) — a 5-minute stale window is invisible to users.
_DROPDOWN_CACHE: dict[str, tuple[float, object]] = {}
_DROPDOWN_TTL_SECONDS = 300


def _cache_get(key: str):
    """The remembered value, or None when there is none or it is too old."""
    entry = _DROPDOWN_CACHE.get(key)
    if entry and entry[0] > time.monotonic():
        return entry[1]
    return None


def _cache_set(key: str, value) -> None:
    """Remember a value for _DROPDOWN_TTL_SECONDS."""
    _DROPDOWN_CACHE[key] = (time.monotonic() + _DROPDOWN_TTL_SECONDS, value)


# ── Preparing a job for the website ──

# Finds an HTML tag, such as <p> or </div>.
_TAG_RE = re.compile(r"<[a-zA-Z/][^>]*>")

# Lines some job boards (RemoteOK) add to catch bots. Useless for our users.
_SPAM_RE = re.compile(
    r"(?:please mention the word|tag [A-Za-z0-9+/=]{10,}|"
    r"this is a beta feature to avoid spam|"
    r"companies can search these words)",
    re.IGNORECASE,
)


def _clean_description(desc: str) -> str:
    """Take out what should not be shown in a description.

    Bot-catching lines are removed. Text that still has HTML tags also goes through
    strip_html, which cuts it down to one paragraph and a few bullets.

    Known weak spot: the whole line goes, so when the job text is on the same line,
    it goes too.
    """
    if not desc:
        return desc
    if _TAG_RE.search(desc):
        desc = strip_html(desc)
    lines = desc.split("\n")
    cleaned = [l for l in lines if not _SPAM_RE.search(l)]
    return "\n".join(cleaned).strip()


def serialize_job(doc: dict, matched_skills: list[str] | None = None) -> dict:
    """Turn a database row into the job the website gets.

    The names change here from database style to website style: apply_url becomes
    applyUrl. `matched_skills` is only given for resume matches."""
    # Logo resolution — single source of truth, no guessing:
    #   1. Source-provided direct URL (RemoteOK's company_logo field)
    #   2. Google favicon of a source-provided real domain
    #   3. null → frontend renders a colored-letter fallback
    logo_url = doc.get("logo_url")
    if not logo_url:
        domain = doc.get("company_domain")
        if domain:
            logo_url = f"https://www.google.com/s2/favicons?domain={domain}&sz=128"

    posted_at = doc.get("posted_at")
    required_skills = doc.get("required_skills") or []
    job = {
        "id": str(doc["id"]),
        "title": doc["title"],
        "company": doc["company"],
        "location": doc["location"],
        # Skills are stored only in required_skills, and shown under the text.
        "description": bake_required_skills(
            _clean_description(doc.get("description") or ""), required_skills
        ),
        "applyUrl": doc["apply_url"],
        "postedAt": posted_at.isoformat() if posted_at else None,
        "source": doc["source_id"],
        "workType": doc["work_type"],
        "experience": doc["experience_level"],
        "requiredSkills": required_skills,
        "logoUrl": logo_url,
    }
    if matched_skills is not None:
        job["matchedSkills"] = matched_skills
    return job


def _page(jobs: list[dict], total: int, skip: int, limit: int) -> dict:
    """The answer for one page of jobs. `total` counts all pages together."""
    return {"jobs": jobs, "total": total, "skip": skip, "limit": limit}


# ── Endpoints ──

# These endpoints are plain `def`, not `async def`: FastAPI then runs each one in
# a worker thread, so waiting for the database never blocks other requests.

@router.get("/api/matches")
@limiter.limit("30/minute")
def get_matches(
    request: Request,
    limit: int = Query(50, ge=1, le=1000),
    skip: int = Query(0, ge=0),
    skills: str = Query(None, description="Comma-separated skills to rank matches by"),
    source: str = Query(None),
    location: str = Query(None),
    type: str = Query(None, description="Comma-separated work types (Remote/Hybrid/On-site)"),
    experience: str = Query(None, description="Comma-separated experience levels"),
    posted: str = Query(None, description="Date range: today, week, or month"),
    sort: str = Query(None, description="relevance (default with skills), newest, or company"),
):
    """Jobs that need at least one of the given skills, best match first. Without
    skills, all jobs, newest first."""
    filters = job_search.build_filter(source, location, type, experience, posted)
    skill_list = [s.strip() for s in (skills or "").split(",") if s.strip()]
    if not skill_list:
        jobs, total = job_search.list_jobs(filters, sort, skip, limit)
        return _page([serialize_job(job) for job in jobs], total, skip, limit)

    # Some skills are tags on the jobs, others must be looked for in the text.
    listed, unlisted = job_search.split_skills(skill_list)
    jobs, total = job_search.match_jobs(listed, unlisted, filters, sort, skip, limit)
    return _page(
        [serialize_job(job, job_search.matched_skills(job, listed, unlisted)) for job in jobs],
        total, skip, limit,
    )


@router.get("/api/search")
@limiter.limit("30/minute")
def search_jobs(
    request: Request,
    q: str = Query(..., min_length=2, description="Search query"),
    limit: int = Query(15, ge=1, le=200),
    skip: int = Query(0, ge=0),
    source: str = Query(None),
    location: str = Query(None),
    type: str = Query(None),
    experience: str = Query(None),
    posted: str = Query(None),
    sort: str = Query(None, description="relevance (default), newest, or company"),
):
    """Jobs with the searched words in their title or skills."""
    words = job_search.search_words(q)
    if not words:
        return _page([], 0, skip, limit)
    filters = job_search.build_filter(source, location, type, experience, posted)
    jobs, total = job_search.search_jobs(words, filters, sort, skip, limit)
    return _page([serialize_job(job) for job in jobs], total, skip, limit)


@router.get("/api/locations")
@limiter.limit("10/minute")
def get_locations(request: Request):
    """Dropdown source. Deduped, work-type-free, formatted as 'City, Country'
    (or 'City' / 'Country' alone when that's all the source gave us).
    Built from `location`, not `location_tokens`, which has lost the pairing of
    city and country."""
    cached = _cache_get("locations")
    if cached is not None:
        return cached

    rows = fetch_all("select distinct location from public.jobs where expired_at is null")
    result = clean_location_names([row["location"] for row in rows])
    _cache_set("locations", result)
    return result


@router.get("/api/sources")
@limiter.limit("10/minute")
def get_sources(request: Request):
    """The job sources that have jobs now, for the Source filter."""
    cached = _cache_get("sources")
    if cached is not None:
        return cached

    rows = fetch_all("select distinct source_id from public.jobs where expired_at is null")
    result = sorted(row["source_id"] for row in rows)
    _cache_set("sources", result)
    return result


def parse_job_id(job_id: str) -> UUID:
    """Answer 400 for an id that can't be real, instead of an error from the
    database. Also used by api/saved_jobs.py."""
    try:
        return UUID(job_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid job ID")


@router.get("/api/jobs/{job_id}")
@limiter.limit("60/minute")
def get_job(job_id: str, request: Request):
    """One job by its id."""
    job = fetch_one("select * from public.jobs where id = %s", (parse_job_id(job_id),))
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return serialize_job(job)
