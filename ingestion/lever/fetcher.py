import requests

from ingestion.processing.companies import fetch_all_companies, load_companies
from ingestion.processing.normalize import extract_bullets, first_paragraph
from ingestion.processing.pipeline import clean_and_save

LEVER_API = "https://api.lever.co/v0/postings/{company}?mode=json"

COMPANIES = load_companies("lever")

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}

WORKPLACE_TYPE_MAP = {
    "on-site": "On-site",
    "onsite": "On-site",
    "remote": "Remote",
    "hybrid": "Hybrid",
}


def fetch_lever_jobs(company: dict) -> list[dict]:
    url = LEVER_API.format(company=company["slug"])
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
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

        description_plain = job.get("descriptionPlain", "")
        intro = first_paragraph(description_plain)
        lists = job.get("lists") or []
        first_bullets = extract_bullets(lists[0].get("content", "")) if lists else []
        description = "\n".join(([intro] if intro else []) + first_bullets)

        all_bullets = [b for lst in lists for b in extract_bullets(lst.get("content", ""), max_bullets=50)]
        detection_text = "\n".join([description_plain] + all_bullets)

        title = job.get("text", "")
        workplace_type = WORKPLACE_TYPE_MAP.get((categories.get("workplaceType") or "").lower())
        
        normalized.append({
            "source": "lever",
            "source_job_id": f"lv_{job['id']}",
            "title": title,
            "company": company["name"],
            "company_domain": company.get("domain", ""),
            "location": location,
            "description": description,
            "detection_text": detection_text,
            "apply_url": job.get("hostedUrl", ""),
            "posted_at": None,
            "work_type": workplace_type,
        })

    return normalized


def main(mp_executor=None):
    clean_and_save(fetch_all_companies(fetch_lever_jobs, COMPANIES), "lever", mp_executor)


if __name__ == "__main__":
    main()
