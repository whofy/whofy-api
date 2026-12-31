"""Collects jobs from Lever, a tool companies use for their careers page.

Each company has its own public job board, so one request is made per company in
data/companies/lever.yml. No API key is needed.

ingest_api.py runs this every day. To run only this source (it saves to the
database in `.env`):
    uv run python -m ingestion.lever.fetcher
"""
from datetime import datetime, timezone

import requests

from ingestion.processing.companies import fetch_all_companies, load_companies
from ingestion.processing.normalize import extract_bullets, first_paragraph
from ingestion.processing.pipeline import clean_and_save

LEVER_API = "https://api.lever.co/v0/postings/{company}?mode=json"

COMPANIES = load_companies("lever")

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}

# From the words Lever uses to the ones we store.
WORKPLACE_TYPE_MAP = {
    "on-site": "On-site",
    "onsite": "On-site",
    "remote": "Remote",
    "hybrid": "Hybrid",
}


def fetch_lever_jobs(company: dict) -> list[dict]:
    """All open jobs of one company, in the shape pipeline.py expects.

    Returns an empty list when the company has no jobs or can't be reached."""
    url = LEVER_API.format(company=company["slug"])
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
        # 404: no board here. The company probably closed it or uses another tool now.
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"  Error fetching {company['name']}: {e}")
        return []

    raw_jobs = resp.json()
    if not raw_jobs:
        return []

    normalized = []
    for job in raw_jobs:
        categories = job.get("categories", {})
        location = categories.get("location", "Not specified")

        # Lever sends the introduction as plain text and each list ("What you'll do",
        # "Requirements") separately. So the two versions of the text are built here,
        # not in pipeline.py: a short one to show (first paragraph and first list)...
        description_plain = job.get("descriptionPlain", "")
        intro = first_paragraph(description_plain)
        lists = job.get("lists") or []
        first_bullets = extract_bullets(lists[0].get("content", "")) if lists else []
        description = "\n".join(([intro] if intro else []) + first_bullets)

        # ...and a long one with everything, to find the skills in.
        all_bullets = [b for lst in lists for b in extract_bullets(lst.get("content", ""), max_bullets=50)]
        detection_text = "\n".join([description_plain] + all_bullets)

        title = job.get("text", "")
        # Known weak spot: Lever sends `workplaceType` beside `categories`, not inside
        # it. So this is always empty, and pipeline.py guesses from the text.
        workplace_type = WORKPLACE_TYPE_MAP.get((categories.get("workplaceType") or "").lower())
        
        normalized.append({
            "source": "lever",
            "source_job_id": f"lv_{job['id']}",  # lv_ = Lever
            "title": title,
            "company": company["name"],
            "company_domain": company.get("domain", ""),
            "location": location,
            "description": description,
            "detection_text": detection_text,
            "apply_url": job.get("hostedUrl", ""),
            # Lever has no publishing date, only the day the job was created. It is a
            # number: milliseconds since 1970.
            "posted_at": datetime.fromtimestamp(job["createdAt"] / 1000, tz=timezone.utc) if job.get("createdAt") else None,
            "work_type": workplace_type,
        })

    return normalized


def main(mp_executor=None):
    """Fetch the jobs of all companies, then clean and save them."""
    clean_and_save(fetch_all_companies(fetch_lever_jobs, COMPANIES), "lever", mp_executor)


if __name__ == "__main__":
    main()
