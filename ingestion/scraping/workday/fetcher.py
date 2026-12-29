"""Collects jobs from Workday, a tool many big companies use for their careers page.

Each company in data/companies/workday.yml has its own site. We ask it for the
same job list its careers page shows, 20 jobs at a time. No API key is needed.
The list has no descriptions, so skills are read from the title only.

Not part of the daily run: only ingest_scrapers.py uses it. To run only this
source (it saves to the database in `.env`):
    uv run python -m ingestion.scraping.workday.fetcher
"""
import re
import time
from datetime import datetime, timezone, timedelta

import requests

from ingestion.processing.companies import fetch_all_companies, load_companies
from ingestion.processing.pipeline import clean_and_save
from ingestion.processing.retention import RETENTION_DAYS

PAGE_SIZE = 20
MAX_JOBS_PER_COMPANY = 1000  # stop here, even if the company has more

COMPANIES = load_companies("workday")

HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)",
}


def _parse_posted_age(posted_on: str) -> int | None:
    """Days since the job was posted. Workday gives words, not a date: "Posted
    Today", "Posted 3 Days Ago", "Posted 30+ Days Ago" (read as 31). None when the
    words are not understood."""
    if not posted_on:
        return None
    m = re.search(r"(\d+)\s*Day", posted_on, re.IGNORECASE)
    if m:
        return int(m.group(1))
    if "today" in posted_on.lower() or "just posted" in posted_on.lower():
        return 0
    if "yesterday" in posted_on.lower():
        return 1
    if "30+" in posted_on:
        return 31
    return None


def _posted_at_from_age(days_ago: int) -> str:
    """The date that many days ago, as an ISO string."""
    dt = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return dt.isoformat()


def fetch_workday_jobs(company: dict) -> list[dict]:
    """The open jobs of one company, in the shape pipeline.py expects. When a page
    can't be read, returns the jobs found so far."""
    jobs_url = company["jobs_url"]
    detail_base = company["detail_base"]
    apply_base = company["apply_base"]

    all_listings = []
    offset = 0

    while offset < MAX_JOBS_PER_COMPANY:
        try:
            resp = requests.post(
                jobs_url,
                json={"limit": PAGE_SIZE, "offset": offset, "searchText": ""},
                headers=HEADERS,
                timeout=30,
            )
            if resp.status_code != 200:
                print(f"  HTTP {resp.status_code} at offset {offset}, stopping")
                break
            data = resp.json()
        except Exception as e:
            print(f"  Error fetching {company['name']} at offset {offset}: {e}")
            break

        postings = data.get("jobPostings", [])
        if not postings:
            break

        total = data.get("total", 0)

        for job in postings:
            posted_on = job.get("postedOn", "")
            days_ago = _parse_posted_age(posted_on)

            if days_ago is not None and days_ago > RETENTION_DAYS:
                continue

            title = job.get("title", "")
            # Known weak spot: a job in several places only says "2 Locations" here.
            location = job.get("locationsText", "Not specified")
            external_path = job.get("externalPath", "")
            apply_url = f"{apply_base}{external_path}" if external_path else ""
            # None, not "" — Job.posted_at is Optional[datetime], and an empty
            # string fails validation, which silently binned every posting whose
            # `postedOn` string we couldn't parse. Undated jobs are a supported
            # case (Lever has no dates at all); the API's `posted` filter falls
            # back to added_at for them. See build_filter in api/job_search.py.
            posted_at = _posted_at_from_age(days_ago) if days_ago is not None else None

            slug = external_path.rstrip("/").rsplit("/", 1)[-1] if external_path else ""
            # wd_ = Workday, then the company and the last part of the job's address.
            source_id = f"wd_{company['name'].lower().replace(' ', '')}_{slug}"

            all_listings.append({
                "title": title,
                "location": location,
                "apply_url": apply_url,
                "posted_at": posted_at,
                "description": None,
                "external_path": external_path,
                "source_id": source_id,
            })

        # Known weak spot: Workday gives the real total only with the first page, and 0
        # after that (seen on Salesforce). So this stops after two pages, 40 jobs.
        offset += PAGE_SIZE
        if offset >= total:
            break
        time.sleep(0.5)

    if not all_listings:
        return []

    # There is no description, so the title and location are the only text in which
    # pipeline.py can look for skills and the work type.
    normalized = []
    for listing in all_listings:
        title = listing["title"]
        location = listing["location"]
        normalized.append({
            "source": "workday",
            "source_job_id": listing["source_id"],
            "title": title,
            "company": company["name"],
            "company_domain": company.get("domain", ""),
            "location": location,
            "raw_description": "",  # Workday API omits descriptions
            "detection_text": f"{title} {location}",
            "apply_url": listing["apply_url"],
            "posted_at": listing["posted_at"],
        })

    return normalized


def main(mp_executor=None):
    """Fetch the jobs of all companies, then clean and save them."""
    clean_and_save(fetch_all_companies(fetch_workday_jobs, COMPANIES), "workday", mp_executor)


if __name__ == "__main__":
    main()
