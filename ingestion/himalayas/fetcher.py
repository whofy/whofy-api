"""Collects jobs from Himalayas, a job board with only remote jobs.

Its API gives all jobs, newest first, 20 at a time. We read page after page and
stop at the first job older than RETENTION_DAYS. No API key is needed.

ingest_api.py runs this every day. To run only this source (it saves to the
database in `.env`):
    uv run python -m ingestion.himalayas.fetcher
"""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

import requests

from ingestion.processing.pipeline import clean_and_save
from ingestion.processing.rate_limiter import TokenBucket
from ingestion.processing.retention import RETENTION_DAYS

API_URL = "https://himalayas.app/jobs/api"
# The API ignores any limit above 20 and returns 20 jobs per page. Stepping
# offsets by 100 therefore skipped 80% of the jobs.
PAGE_SIZE = 20
# Offsets above 10,000 are rejected with HTTP 400. The API is newest-first, so
# the first 10,000 jobs cover the retention window, as long as fewer than that are
# posted in RETENTION_DAYS.
#
# Known weak spot: Himalayas says `offset` will be removed. Its replacement is
# `cursor`, where every page gives the address of the next one.
MAX_OFFSET = 10000
MAX_RETRIES = 3

# Shared across all worker threads: real global 1 req/sec cap, regardless
# of how many threads are running. Prevents the 429s previously seen in
# production runs.
_BUCKET = TokenBucket(rate=1.0)

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}


def _cutoff_ts() -> int:
    """Jobs posted before this moment are too old. In seconds, like `pubDate`."""
    return int((datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)).timestamp())


def _fetch_page(offset: int) -> dict:
    """One page of jobs, starting at job number `offset`. Tries up to three times,
    then raises the error."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            _BUCKET.acquire()
            resp = requests.get(
                API_URL,
                params={"limit": PAGE_SIZE, "offset": offset},
                headers=HEADERS,
                timeout=30,
            )
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            # A 4xx (other than 429) is a permanent rejection, so retrying
            # only burns time.
            if status is not None and 400 <= status < 500 and status != 429:
                raise
            if attempt < MAX_RETRIES:
                wait = attempt * 5
                print(f"  Retry {attempt}/{MAX_RETRIES} for offset {offset} (waiting {wait}s): {e}")
                time.sleep(wait)
            else:
                raise


def _location_from(job: dict) -> str:
    """The countries an applicant may live in, or "Remote" when there is no limit."""
    restrictions = job.get("locationRestrictions") or []
    if restrictions:
        return ", ".join(restrictions)
    return "Remote"


def _posted_at(job: dict):
    pub = job.get("pubDate")
    if not pub:
        return None
    return datetime.fromtimestamp(int(pub), tz=timezone.utc)


def fetch_himalayas_jobs() -> list[dict]:
    """All jobs inside the retention window, in the shape pipeline.py expects.

    The first page tells how many jobs there are. The other pages are then
    fetched four at a time. A page that fails is reported and skipped."""
    cutoff = _cutoff_ts()
    all_jobs = []

    try:
        first_page = _fetch_page(0)
    except requests.RequestException as e:
        print(f"  Error fetching initial page: {e}")
        return []

    jobs = first_page.get("jobs", [])
    total = first_page.get("totalCount", 0)

    def _process_jobs(jobs_list):
        """Convert one page. Also tells if it reached a job that is too old, which
        means everything after it is too old as well."""
        processed = []
        hit_old = False
        for job in jobs_list:
            pub = job.get("pubDate")
            if pub and int(pub) < cutoff:
                hit_old = True
                break

            title = job.get("title", "")
            raw_desc = job.get("description", "")
            location = _location_from(job)
            processed.append({
                "source": "himalayas",
                "source_job_id": f"hml_{job.get('guid', '')}",  # hml_ = Himalayas
                "title": title,
                "company": job.get("companyName", ""),
                "company_domain": "",
                "location": location,
                # Remote-only board. `location` is where applicants may live, not an office.
                "work_type": "Remote",
                "raw_description": raw_desc,
                "apply_url": job.get("applicationLink", ""),
                "posted_at": _posted_at(job),
            })
        return processed, hit_old

    first_processed, first_hit_old = _process_jobs(jobs)
    all_jobs.extend(first_processed)

    if first_hit_old or total <= PAGE_SIZE:
        return all_jobs

    offsets = list(range(PAGE_SIZE, min(total, MAX_OFFSET + PAGE_SIZE), PAGE_SIZE))

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(_fetch_page, offset) for offset in offsets]

        # Consume in ascending-offset order, NOT completion order. The API
        # returns newest-first, so "this page holds a job older than the
        # cutoff" only means "stop" once every earlier page has been read.
        # With as_completed(), a high-offset page can finish first and end
        # the loop while recent low-offset pages are still in flight —
        # silently dropping them, differently on every run.
        for offset, future in zip(offsets, futures):
            try:
                data = future.result()
            except requests.RequestException as e:
                print(f"  Error fetching page at offset {offset}: {e}")
                continue

            page_jobs = data.get("jobs", [])
            if not page_jobs:
                continue

            processed, hit_old = _process_jobs(page_jobs)
            all_jobs.extend(processed)

            if len(all_jobs) % 5000 < PAGE_SIZE * 4: # roughly log every 5000
                print(f"  ... fetched ~{len(all_jobs)} jobs so far")

            if hit_old:
                # Every remaining offset is older than the cutoff. Cancel the
                # queued pages — letting the `with` block drain them was
                # fetching the whole catalogue on every run.
                executor.shutdown(wait=False, cancel_futures=True)
                break

    return all_jobs


def main(mp_executor=None):
    """Fetch the jobs, then clean and save them."""
    clean_and_save(fetch_himalayas_jobs(), "himalayas", mp_executor)


if __name__ == "__main__":
    main()
