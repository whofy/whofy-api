"""Collects jobs from Greenhouse, a tool many companies use for their careers page.

Each company has its own public job board, so one request is made per company in
data/companies/greenhouse.yml. No API key is needed.

ingest_api.py runs this every day. To run only this source (it saves to the
database in `.env`):
    uv run python -m ingestion.greenhouse.fetcher
"""
from datetime import datetime

import requests

from ingestion.processing.companies import fetch_all_companies, load_companies
from ingestion.processing.pipeline import clean_and_save

# content=true adds the job description, which is left out otherwise.
GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"

COMPANIES = load_companies("greenhouse")

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}


def fetch_greenhouse_jobs(company: dict) -> list[dict]:
    """All open jobs of one company, in the shape pipeline.py expects.

    Returns an empty list when the company has no jobs or can't be reached."""
    url = GREENHOUSE_API.format(board_token=company["board_token"])
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
        # 404: no board here. The company probably closed it or uses another tool now.
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"  Error fetching {company['name']}: {e}")
        return []

    data = resp.json()
    raw_jobs = data.get("jobs", [])
    if not raw_jobs:
        return []

    normalized = []
    for job in raw_jobs:
        location = job.get("location", {}).get("name", "Not specified")
        title = job.get("title", "")
        raw_content = job.get("content", "")
        normalized.append({
            "source": "greenhouse",
            "source_job_id": f"gh_{job['id']}",  # gh_ = Greenhouse
            "title": title,
            "company": company["name"],
            "company_domain": company.get("domain", ""),
            "location": location,
            "raw_description": raw_content,
            "apply_url": job.get("absolute_url", ""),
            # Known weak spot: updated_at is the last edit, not the day the job was
            # posted. The real date is in `first_published`.
            "posted_at": datetime.fromisoformat(job.get("updated_at").replace("Z", "+00:00")) if job.get("updated_at") else None,
        })

    return normalized


def main(mp_executor=None):
    """Fetch the jobs of all companies, then clean and save them."""
    clean_and_save(fetch_all_companies(fetch_greenhouse_jobs, COMPANIES), "greenhouse", mp_executor)


if __name__ == "__main__":
    main()
