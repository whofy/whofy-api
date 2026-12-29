"""Collects jobs from RemoteOK, a job board with only remote jobs.

One request returns all its jobs. No API key is needed.

Some of its descriptions contain a line like "please mention the word ...", meant
to catch bots. api/jobs.py takes that line out when it shows the job.

ingest_api.py runs this every day. To run only this source (it saves to the
database in `.env`):
    uv run python -m ingestion.remoteok.fetcher
"""
from datetime import datetime

import requests

from ingestion.processing.pipeline import clean_and_save

REMOTEOK_API = "https://remoteok.com/api"

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}


def fetch_remoteok_jobs() -> list[dict]:
    """All jobs on RemoteOK, in the shape pipeline.py expects. An empty list when
    the site can't be reached."""
    try:
        resp = requests.get(REMOTEOK_API, headers=HEADERS, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"  Error fetching RemoteOK: {e}")
        return []

    raw_jobs = resp.json()
    # The first item is a legal notice, not a job. It has no id.
    if raw_jobs and isinstance(raw_jobs[0], dict) and "id" not in raw_jobs[0]:
        raw_jobs = raw_jobs[1:]

    normalized = []
    for job in raw_jobs:
        raw_description = job.get("description", "")
        title = job.get("position", "")
        location = job.get("location") or "Remote"
        normalized.append({
            "source": "remoteok",
            "source_job_id": f"rok_{job.get('id', '')}",  # rok_ = RemoteOK
            "title": title,
            "company": job.get("company", ""),
            "location": location,
            "work_type": "Remote",  # RemoteOK is a remote-only board; "US Only" is who may apply
            "raw_description": raw_description,
            "apply_url": job.get("url", ""),
            "posted_at": datetime.fromisoformat(job.get("date").replace("Z", "+00:00")) if job.get("date") else None,
            # RemoteOK is the only source that hands us a ready-made logo URL directly.
            "logo_url": job.get("company_logo") or None,
        })

    return normalized


def main(mp_executor=None):
    """Fetch the jobs, then clean and save them."""
    clean_and_save(fetch_remoteok_jobs(), "remoteok", mp_executor)


if __name__ == "__main__":
    main()
