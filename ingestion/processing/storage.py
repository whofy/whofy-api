"""Save collected jobs in the database. The last step for every source.

`save_jobs` is the main function. It cleans the locations, marks jobs that look
the same on two sources, checks every job against models/job.py, and writes them
to public.jobs. The rest of the file is its helpers, the daily cleanup and the
job counts.

Run this file directly to print how many jobs each source has:
    uv run python -m ingestion.processing.storage
"""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import yaml

from db.postgres import connect
from ingestion.processing.checks import is_non_english, is_too_old
from ingestion.processing.retention import RETENTION_DAYS
from models.job import Job

# Most jobs saved from one source in one run. Above it, the newest are kept.
DEFAULT_SOURCE_CAP = 20000
# Jobs sent to the database at a time. Each batch is committed on its own, so an
# error later does not undo the batches already saved.
_SAVE_BATCH_SIZE = 1000


# ── Safe text and rejected jobs ──

def _clean_text(value):
    """Make text safe for Postgres, which rejects NUL characters and broken
    Unicode. One such character in one job would fail its whole batch."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {_clean_text(k): _clean_text(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_text(v) for v in value]
    return value


def _log_rejections(source: str, rejected: list[tuple[dict, Exception]]) -> None:
    """Persist schema-rejected payloads so we can inspect them later. Writes
    are best-effort — a logging failure must never break ingestion."""
    if not rejected:
        return
    try:
        rows = [
            (
                source,
                _as_text(job.get("source_job_id")),
                _as_text(job.get("title")),
                _as_text(job.get("company")),
                type(error).__name__,
                _clean_text(str(error)[:2000]),
                json.dumps(_clean_text(job), default=str),
            )
            for job, error in rejected
        ]
        with connect() as conn, conn.cursor() as cur:
            cur.executemany(
                """
                insert into public.ingestion_rejections
                  (source_id, source_job_id, title, company, error_type, error_message, raw_payload)
                values (%s, %s, %s, %s, %s, %s, %s::jsonb)
                """,
                rows,
            )
    except Exception as log_err:
        print(f"[{source}] failed to log {len(rejected)} rejections: {log_err}")


def _as_text(value) -> str | None:
    return None if value is None else _clean_text(str(value))


# ── Spotting the same job on two sources ──

# Company legal suffixes — stripped when computing canonical_fingerprint so
# "Anthropic PBC" and "Anthropic" collapse to the same key.
_LEGAL_SUFFIXES_RE = re.compile(
    r"\b(inc|llc|corp|corporation|ltd|limited|pbc|gmbh|co)\b",
    re.IGNORECASE,
)


def _canonical_fingerprint(company: str, title: str, location: str) -> UUID | None:
    """
    Cross-source dedup key. Same real-world job on multiple sources → same fingerprint.
    Consumed by maintenance/dedupe_jobs.py to remove duplicate rows.

    The text is hashed to 16 bytes because it is only ever compared, never read.
    Returns None when any part has no letters or digits left (a title written
    entirely in another script, say): too little to call two jobs the same.
    """
    def norm(s: str) -> str:
        s = (s or "").lower()
        s = _LEGAL_SUFFIXES_RE.sub("", s)
        s = re.sub(r"[^a-z0-9]", "", s)
        return s
    parts = [norm(company), norm(title), norm(location)]
    if not all(parts):
        return None
    # MD5 is fine here: this is a lookup key, not a security feature.
    return UUID(hashlib.md5("||".join(parts).encode(), usedforsecurity=False).hexdigest())


# ── Location canonicalization data loaded from data/locations.yml ──
# To add cities/countries/states/remote-keywords, edit data/locations.yml.
_LOCATIONS_YML = Path(__file__).parent.parent.parent / 'data' / 'locations.yml'
_loc_data = yaml.safe_load(_LOCATIONS_YML.read_text(encoding='utf-8'))
COUNTRY_CODE_MAP = _loc_data['country_codes']
KNOWN_CITIES = _loc_data['known_cities']
_STATES = set(_loc_data['states'])
REMOTE_KEYWORDS = set(_loc_data['remote_keywords'])

# Extra text taken out of a location before reading it.
STRIP_PATTERNS = [
    # After a hyphen: "Berlin - Mitte, Germany" -> "Berlin, Germany".
    re.compile(r"\s*-\s*[^,]+(?=,|$)"),
    # In brackets: "San Francisco (HQ)" -> "San Francisco".
    re.compile(r"\s*\([^)]*\)\s*"),
]


_TOKEN_SPLIT_RE = re.compile(r"[;,]\s*")


def _tokenize_location(location: str) -> list[str]:
    """Split a normalized location string into a searchable token array.

    Powers the location filter in api/job_search.py. Each piece separated by
    comma or semicolon becomes one lowercase token:

        "Bengaluru, India"                       → ["bengaluru", "india"]
        "Berlin, Germany; London, United Kingdom" → ["berlin", "germany",
                                                    "london", "united kingdom"]
        "Remote"                                  → ["remote"]

    Searching this array can use an index, so it is fast. It works for exact
    picks like "Bengaluru, India" (both tokens must be there) and for broad
    ones like just "India".
    """
    if not location:
        return []
    seen: set[str] = set()
    tokens: list[str] = []
    for part in _TOKEN_SPLIT_RE.split(location):
        part = part.strip().lower()
        if part and part not in seen:
            seen.add(part)
            tokens.append(part)
    return tokens


def _normalize_location(raw: str) -> str:
    """Write a location the same way for every source: "City, Country".

        "Bengaluru, Karnataka, IN"  → "Bengaluru, India"
        "Mumbai"                    → "Mumbai, India"
        "Work from home"            → "Remote"
        "Remote; London, UK"        → "London, United Kingdom"

    When the parts disagree ("Paris, France, Germany"), the text is kept as it
    came.

    Known weak spots: US state codes are read as countries ("Indianapolis, IN"
    becomes India), and names with a hyphen are cut ("Winston-Salem" becomes
    "Winston").
    """
    if not raw or not raw.strip():
        return ""

    loc = raw.strip()

    if loc.lower() in REMOTE_KEYWORDS:
        return "Remote"

    # Several places: clean each one, and leave out "Remote" if there is a real one.
    if ";" in loc:
        parts = [_normalize_location(p.strip()) for p in loc.split(";")]
        seen = set()
        unique = []
        for p in parts:
            if p and p not in seen and p != "Remote":
                seen.add(p)
                unique.append(p)
        return "; ".join(unique) if unique else "Remote"

    for pattern in STRIP_PATTERNS:
        loc = pattern.sub("", loc)

    parts = [p.strip() for p in loc.split(",") if p.strip()]
    if not parts:
        return raw.strip()

    city = None
    country = None
    conflict = False

    for part in parts:
        lower = part.lower().strip()
        if lower in COUNTRY_CODE_MAP:
            matched_country = COUNTRY_CODE_MAP[lower]
            if country and country != matched_country:
                conflict = True
            country = matched_country
        elif lower in KNOWN_CITIES:
            city_name = part.strip()
            # If city is already set and it's a different city, conflict
            if city and city.lower() != city_name.lower():
                conflict = True
            city = city_name
            
            matched_country = KNOWN_CITIES[lower]
            if country and country != matched_country:
                conflict = True
            if not country:
                country = matched_country

    if conflict:
        return raw.strip()

    # No city we know: take the first part that is not a country or a state.
    if not city:
        for part in parts:
            lower = part.lower().strip()
            if lower not in COUNTRY_CODE_MAP and lower not in KNOWN_CITIES:
                if lower not in _STATES:
                    city = part.strip()
                    break

    if city and country:
        return f"{city}, {country}"
    if city:
        return city
    if country:
        return country
    return parts[0]


# ── Saving ──

# The oldest possible date, for jobs without one.
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def _posted_sort_key(job: dict) -> datetime:
    """Sort key for the source-cap truncation in save_jobs.

    This runs before the check against models/job.py, so `posted_at` can still
    be a datetime, an ISO string or None. The key must always be a datetime:
    Python can't compare a date with text, and that error once failed a whole
    source.

    Undated jobs sort last; they're kept only if there's room under the cap.
    """
    pa = job.get("posted_at")
    if isinstance(pa, str):
        try:
            pa = datetime.fromisoformat(pa.replace("Z", "+00:00"))
        except ValueError:
            return _EPOCH
    if isinstance(pa, datetime):
        return pa if pa.tzinfo else pa.replace(tzinfo=timezone.utc)
    return _EPOCH


def save_jobs(jobs: list[dict], source: str, cap: int = DEFAULT_SOURCE_CAP) -> dict:
    """Save one source's jobs and return the counts for the log.

    1. Drop jobs that are too old or not in English.
    2. Clean the location and company, and add the search tokens and fingerprint.
    3. Keep only the newest `cap` jobs.
    4. Check each job against models/job.py. The ones that fail are logged in
       public.ingestion_rejections.
    5. Write the rest in batches. In the counts, `upserted` means new jobs and
       `modified` means jobs we already had.
    """
    if not jobs:
        return {"source": source, "upserted": 0, "modified": 0, "capped": False}

    before = len(jobs)
    jobs = [j for j in jobs if not is_too_old(j.get("posted_at"))]
    too_old = before - len(jobs)

    before_lang = len(jobs)
    # process_jobs_batch has already checked the language of its jobs (lang_checked).
    jobs = [
        j for j in jobs
        if j.get("lang_checked") or not is_non_english(j.get("title"), j.get("description"))
    ]
    non_english = before_lang - len(jobs)

    for job in jobs:
        raw_loc = job.get("location", "")
        if raw_loc:
            job["location"] = _normalize_location(raw_loc)
        # Worked out here, so the API's location filter can use an index.
        job["location_tokens"] = _tokenize_location(job.get("location", ""))
        # Trim company — leading/trailing whitespace corrupts "Company A-Z"
        # sort because " Foo" (0x20) sorts before "*Foo" (0x2A) etc.
        raw_company = job.get("company")
        if isinstance(raw_company, str):
            job["company"] = raw_company.strip()

    for job in jobs:
        # Cross-source dedup key — populated on every save. Same real-world job
        # from multiple sources gets the same value. Cleanup handled by
        # maintenance/dedupe_jobs.py running after ingestion.
        job["canonical_fingerprint"] = _canonical_fingerprint(
            job.get("company", ""),
            job.get("title", ""),
            job.get("location", ""),
        )

    capped = False
    if len(jobs) > cap:
        jobs = sorted(jobs, key=_posted_sort_key, reverse=True)[:cap]
        capped = True

    now = datetime.now(timezone.utc)
    # Keyed by source_job_id: a source sometimes lists a job twice in one run,
    # and Postgres refuses to upsert the same row twice in one statement.
    # The later copy wins.
    rows: dict[str, dict] = {}
    rejected: list[tuple[dict, Exception]] = []
    for job in jobs:
        try:
            valid = Job.model_validate(
                _clean_text({**job, "source_id": source, "added_at": now, "last_seen_at": now})
            )
        except Exception as e:
            rejected.append((job, e))
            continue
        rows[valid.source_job_id] = valid.model_dump(mode="json")

    result_info = {
        "source": source,
        "upserted": 0,
        "modified": 0,
        "capped": capped,
        "total_processed": len(jobs),
        "too_old_skipped": too_old,
        "non_english_skipped": non_english,
        "schema_rejected": len(rejected),
    }

    if rows:
        to_save = list(rows.values())
        with connect() as conn:
            for i in range(0, len(to_save), _SAVE_BATCH_SIZE):
                batch = to_save[i:i + _SAVE_BATCH_SIZE]
                inserted, updated = conn.execute(_UPSERT_JOBS, (json.dumps(batch),)).fetchone()
                conn.commit()
                result_info["upserted"] += inserted
                result_info["modified"] += updated

    if rejected:
        print(f"[{source}] SCHEMA REJECTED: {len(rejected)} jobs")
        _log_rejections(source, rejected)

    return result_info


# Insert new jobs; refresh the ones we already have. added_at keeps its first
# value. A job that is listed again is live, so any expired_at is cleared.
# `xmax = 0` is true only for rows that were just inserted.
_UPSERT_JOBS = """
with saved as (
  insert into public.jobs as j (
    source_id, source_job_id, canonical_fingerprint, title, company, company_domain,
    logo_url, location, location_tokens, apply_url, description, work_type,
    experience_level, required_skills, posted_at, added_at, last_seen_at
  )
  select
    source_id, source_job_id, canonical_fingerprint, title, company, company_domain,
    logo_url, location, location_tokens, apply_url, description, work_type,
    experience_level, required_skills, posted_at, added_at, last_seen_at
  from jsonb_to_recordset(%s::jsonb) as r (
    source_id text, source_job_id text, canonical_fingerprint uuid, title text,
    company text, company_domain text, logo_url text, location text,
    location_tokens text[], apply_url text, description text, work_type text,
    experience_level text, required_skills text[], posted_at timestamptz,
    added_at timestamptz, last_seen_at timestamptz
  )
  on conflict (source_id, source_job_id) do update set
    canonical_fingerprint = excluded.canonical_fingerprint,
    title                 = excluded.title,
    company               = excluded.company,
    company_domain        = excluded.company_domain,
    logo_url              = excluded.logo_url,
    location              = excluded.location,
    location_tokens       = excluded.location_tokens,
    apply_url             = excluded.apply_url,
    description           = excluded.description,
    work_type             = excluded.work_type,
    experience_level      = excluded.experience_level,
    required_skills       = excluded.required_skills,
    posted_at             = excluded.posted_at,
    last_seen_at          = excluded.last_seen_at,
    expired_at            = null
  returning (xmax = 0) as inserted
)
select count(*) filter (where inserted), count(*) filter (where not inserted) from saved
"""


# ── Used by the runner and the cleanup script ──

def check_database() -> None:
    """Fail before fetching anything if the database is unreachable or empty of
    tables. The tables themselves come from supabase/migrations."""
    with connect() as conn:
        conn.execute("select 1 from public.job_sources limit 1")
    print("Database ready.")


def cleanup_old_data() -> dict:
    """Delete jobs older than RETENTION_DAYS (by last_seen_at or posted_at) and
    trim old rejections. Jobs somebody saved are kept and marked expired.
    The rules live in public.cleanup_old_data(), in supabase/migrations."""
    with connect() as conn:
        return conn.execute("select public.cleanup_old_data(%s)", (RETENTION_DAYS,)).fetchone()[0]


def get_collection_stats() -> dict:
    """How many jobs are stored, in total and for each source."""
    with connect() as conn:
        per_source = dict(
            conn.execute("select source_id, count(*) from public.jobs group by source_id").fetchall()
        )
    return {"total_jobs": sum(per_source.values()), "per_source": per_source}


if __name__ == "__main__":
    stats = get_collection_stats()
    print(f"Total jobs in DB: {stats['total_jobs']}")
    print("Per source:")
    for source, count in stats["per_source"].items():
        cap_note = " (at/near cap)" if count >= DEFAULT_SOURCE_CAP * 0.9 else ""
        print(f"  {source}: {count}{cap_note}")
