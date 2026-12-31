"""Collects jobs from Adzuna, a search engine that gathers jobs from many sites.

Adzuna can't give "all jobs", only the results of a search. So every search word
below is tried in every country, and only the first page (50 newest jobs) is
read. It needs a free key and has call limits, which the rest of this file is
careful about. It gives only the beginning of each description.

ingest_api.py runs this every day. To run only this source (it saves to the
database in `.env`):
    uv run python -m ingestion.adzuna.fetcher
"""
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import requests

from config.settings import settings
from ingestion.processing.pipeline import clean_and_save
from ingestion.processing.rate_limiter import TokenBucket

ADZUNA_APP_ID = settings.adzuna_app_id
ADZUNA_APP_KEY = settings.adzuna_app_key
ADZUNA_API = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"

MAX_RETRIES = 3
# Stop collecting at this many jobs. Today's searches give at most 9,000.
RAW_JOB_CAP = 12000
# Adzuna free tier is ~25 calls/minute = ~0.42/sec. Shared across all worker
# threads so the actual global rate matches the quota, regardless of how many
# threads are running.
_BUCKET = TokenBucket(rate=0.4)

# Give up after this many failed searches: then Adzuna itself is down. It is two
# whole countries, so a problem in one country does not stop the others.
MAX_FAILED_SEARCHES = 30

class RateLimitExhausted(Exception):
    """Signals the daily quota is exhausted so main() can stop early instead of
    grinding through every remaining query with failed calls."""
    pass


class SearchFailed(Exception):
    """Adzuna had a problem with this one search. The others can still work."""
    pass

COUNTRIES = ["in", "us", "gb", "ca", "au", "de", "fr", "nl", "br", "sg", "nz", "pl"]

SEARCH_QUERIES = [
    "software engineer",
    "frontend developer",
    "backend developer",
    "fullstack developer",
    "data engineer",
    "data scientist",
    "machine learning engineer",
    "devops engineer",
    "mobile developer",
    "security engineer",
    "site reliability engineer",
    "product manager",
    "UI UX designer",
    "engineering manager",
    "QA engineer",
]

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}


def fetch_adzuna_jobs(country: str, query: str, max_pages: int = 10) -> list[dict]:
    """The newest jobs for one search in one country, in the shape pipeline.py
    expects. Returns what it has so far when a page can't be read. Raises
    RateLimitExhausted when our limit is used up, and SearchFailed when Adzuna keeps
    giving a server error."""
    if not ADZUNA_APP_ID or not ADZUNA_APP_KEY:
        print("  ADZUNA_APP_ID and ADZUNA_APP_KEY not set, skipping")
        return []

    all_jobs = []

    for page in range(1, max_pages + 1):
        url = ADZUNA_API.format(country=country, page=page)
        params = {
            "app_id": ADZUNA_APP_ID,
            "app_key": ADZUNA_APP_KEY,
            "results_per_page": 50,
            "what": query,
            "category": "it-jobs",
            "sort_by": "date",
        }

        resp = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                _BUCKET.acquire()
                resp = requests.get(url, params=params, headers=HEADERS, timeout=30)
            except requests.RequestException as e:
                # Only the kind of error: its text has the web address with our key.
                print(f"  Error fetching Adzuna ({country}) page {page}: {type(e).__name__}")
                resp = None
                break

            # 429 = our limit is used up; 500/502/503/504 = a problem at Adzuna.
            # Both get retried with backoff.
            if resp.status_code in (429, 500, 502, 503, 504):
                if attempt == MAX_RETRIES:
                    print(f"  Adzuna ({country}) page {page} still failing (HTTP {resp.status_code}) after {MAX_RETRIES} tries.")
                    if resp.status_code == 429:
                        raise RateLimitExhausted()
                    raise SearchFailed(f"HTTP {resp.status_code}")
                backoff = 2 ** attempt
                print(f"  HTTP {resp.status_code} ({country}, page {page}), retry {attempt}/{MAX_RETRIES} in {backoff:.0f}s...")
                time.sleep(backoff)
                continue

            break

        if resp is None:
            break
        if resp.status_code == 400:
            break
        if resp.status_code != 200:
            print(f"  Error fetching Adzuna ({country}) page {page}: HTTP {resp.status_code}")
            break

        data = resp.json()
        results = data.get("results", [])
        if not results:
            break

        for job in results:
            location = job.get("location", {})
            # From big to small: "UK, London". Known weak spot: when the city is not in
            # data/locations.yml, storage.py keeps the state or county instead.
            location_str = ", ".join(location.get("area", [])) if location.get("area") else "Not specified"
            title = job.get("title", "")
            raw_description = job.get("description", "")
            all_jobs.append({
                "source": "adzuna",
                "source_job_id": f"adz_{job.get('id', '')}",  # adz_ = Adzuna
                "title": title,
                "company": job.get("company", {}).get("display_name", ""),
                "location": location_str,
                "raw_description": raw_description,
                "apply_url": job.get("redirect_url", ""),
                "posted_at": datetime.fromisoformat(job.get("created").replace("Z", "+00:00")) if job.get("created") else None,
            })

    return all_jobs


def _fetch_wrapper(country, query):
    """One search, first page only. None means the quota is used up."""
    try:
        return fetch_adzuna_jobs(country, query, max_pages=1)
    except RateLimitExhausted:
        return None


def main(mp_executor=None):
    """Run every search in every country, three at a time, then clean and save the
    jobs. The same job often comes up in several searches, so it is kept once."""
    if not ADZUNA_APP_ID or not ADZUNA_APP_KEY:
        raise RuntimeError("ADZUNA_APP_ID and ADZUNA_APP_KEY not set")

    all_jobs = []
    failed_searches = 0
    seen_ids = set()

    tasks = []
    for country in COUNTRIES:
        for query in SEARCH_QUERIES:
            tasks.append((country, query))

    with ThreadPoolExecutor(max_workers=3) as executor:
        future_to_task = {executor.submit(_fetch_wrapper, c, q): (c, q) for c, q in tasks}
        
        for future in as_completed(future_to_task):
            c, q = future_to_task[future]
            try:
                jobs = future.result()
            except SearchFailed:
                failed_searches += 1
                if failed_searches >= MAX_FAILED_SEARCHES:
                    print(f"  {failed_searches} searches failed, Adzuna seems to be down. Saving what we have so far.")
                    executor.shutdown(wait=False, cancel_futures=True)
                    break
                continue
            except Exception as e:
                print(f"  Error fetching Adzuna jobs ({c.upper()}, '{q}'): {e}")
                continue

            if jobs is None:
                print("  Stopping early — saving what we have so far. The 24h scheduler will top up next run.")
                # Drop the queued (country, query) tasks. Without this, the
                # `with` block's shutdown(wait=True) still runs every one of
                # them — each burning 2s+4s of retry backoff against a
                # quota we already know is dead.
                executor.shutdown(wait=False, cancel_futures=True)
                break

            print(f"Fetched Adzuna jobs ({c.upper()}, '{q}') -> {len(jobs)} jobs")
            for job in jobs:
                if job["source_job_id"] not in seen_ids:
                    seen_ids.add(job["source_job_id"])
                    all_jobs.append(job)

            if len(all_jobs) >= RAW_JOB_CAP:
                executor.shutdown(wait=False, cancel_futures=True)
                break

    if failed_searches:
        print(f"{failed_searches} of {len(tasks)} Adzuna searches failed.")
    clean_and_save(all_jobs, "adzuna", mp_executor)


if __name__ == "__main__":
    main()
