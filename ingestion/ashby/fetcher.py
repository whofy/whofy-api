from datetime import datetime

import requests

from ingestion.processing.companies import fetch_all_companies, load_companies
from ingestion.processing.pipeline import clean_and_save

ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board/{company}"

COMPANIES = load_companies("ashby")

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}


def fetch_ashby_jobs(company: dict) -> list[dict]:
    url = ASHBY_API.format(company=company["slug"])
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
        title = job.get("title", "")
        location = job.get("location", "Not specified")
        if isinstance(location, dict):
            location = location.get("name", "Not specified")

        raw_description = job.get("descriptionHtml", "") or job.get("description", "")
        
        job_url = job.get("jobUrl", "")
        if not job_url:
            job_url = f"https://jobs.ashbyhq.com/{company['slug']}/{job.get('id', '')}"
            
        normalized.append({
            "source": "ashby",
            "source_job_id": f"ash_{job.get('id', '')}",
            "title": title,
            "company": company["name"],
            "company_domain": company.get("domain", ""),
            "location": location,
            "raw_description": raw_description,
            "apply_url": job_url,
            "posted_at": datetime.fromisoformat(job.get("publishedAt").replace("Z", "+00:00")) if job.get("publishedAt") else None,
        })

    return normalized


def main(mp_executor=None):
    clean_and_save(fetch_all_companies(fetch_ashby_jobs, COMPANIES), "ashby", mp_executor)


if __name__ == "__main__":
    main()
