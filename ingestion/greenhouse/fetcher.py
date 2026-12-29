from datetime import datetime

import requests

from ingestion.processing.companies import fetch_all_companies, load_companies
from ingestion.processing.pipeline import clean_and_save

GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"

COMPANIES = load_companies("greenhouse")

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}


def fetch_greenhouse_jobs(company: dict) -> list[dict]:
    url = GREENHOUSE_API.format(board_token=company["board_token"])
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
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
            "source_job_id": f"gh_{job['id']}",
            "title": title,
            "company": company["name"],
            "company_domain": company.get("domain", ""),
            "location": location,
            "raw_description": raw_content,
            "apply_url": job.get("absolute_url", ""),
            "posted_at": datetime.fromisoformat(job.get("updated_at").replace("Z", "+00:00")) if job.get("updated_at") else None,
        })

    return normalized


def main(mp_executor=None):
    clean_and_save(fetch_all_companies(fetch_greenhouse_jobs, COMPANIES), "greenhouse", mp_executor)


if __name__ == "__main__":
    main()
