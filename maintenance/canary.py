"""
Weekly source canary — pings each ingestion source with the smallest probe
possible and asserts the response is healthy.

Purpose: catch silent breakage (source returns 0 jobs, changes URL, changes
data shape) weeks before the daily ingestion accumulates missing data.

Exits with non-zero when any source fails so GitHub Actions marks the run
red → repo watchers get an email.

Only probes API-based sources. Scrapers (Workday/WWR/HN) are too
heavy for a weekly heartbeat.

It saves nothing, so it is safe to run by hand. Adzuna's keys are not read from
`.env` here, so without them in the environment that one check fails:
    uv run python -m maintenance.canary

Known weak spots:
- Each check reads only the first page of one company or search. A problem that
  starts on the second page goes unnoticed.
- If Anthropic, Spotify or OpenAI leaves its hiring tool, the check fails although
  the source still works. Then pick another company here.
"""
import os
import sys
import time

import requests

HEADERS = {
    "User-Agent": "Whofy Job Aggregator canary (contact: whofyteam@gmail.com)"
}

TIMEOUT = 20
MIN_JOBS = 1  # a healthy probe should return at least this many jobs


class ProbeFailure(Exception):
    """A source answered, but not the way we need."""
    pass


def _get_json(url: str, params: dict | None = None) -> dict | list:
    """The JSON from an address. Any status other than 200 is a failure."""
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    except requests.RequestException as e:
        # Not the error's own text: for Adzuna that has the address with our key.
        raise ProbeFailure(f"{type(e).__name__} from {url}") from None
    if resp.status_code != 200:
        raise ProbeFailure(f"HTTP {resp.status_code} from {url}")
    return resp.json()


# ── One check per source ──
# Each returns the number of jobs found, or raises an error. They also look for the
# field with the job title: if that is gone, the source changed its format
# ("schema drift") and our fetcher needs a change too.

def probe_greenhouse() -> int:
    """Anthropic reliably has open roles — good stable canary target."""
    data = _get_json("https://boards-api.greenhouse.io/v1/boards/anthropic/jobs")
    jobs = data.get("jobs", []) if isinstance(data, dict) else []
    if len(jobs) < MIN_JOBS:
        raise ProbeFailure(f"only {len(jobs)} jobs (expected ≥ {MIN_JOBS})")
    if not jobs[0].get("title"):
        raise ProbeFailure("first job missing 'title' — schema drift?")
    return len(jobs)


def probe_lever() -> int:
    data = _get_json("https://api.lever.co/v0/postings/spotify?mode=json")
    if not isinstance(data, list):
        raise ProbeFailure(f"expected list, got {type(data).__name__}")
    if len(data) < MIN_JOBS:
        raise ProbeFailure(f"only {len(data)} jobs")
    if not data[0].get("text"):
        raise ProbeFailure("first job missing 'text' field — schema drift?")
    return len(data)


def probe_ashby() -> int:
    data = _get_json("https://api.ashbyhq.com/posting-api/job-board/openai")
    jobs = data.get("jobs", []) if isinstance(data, dict) else []
    if len(jobs) < MIN_JOBS:
        raise ProbeFailure(f"only {len(jobs)} jobs")
    if not jobs[0].get("title"):
        raise ProbeFailure("first job missing 'title' — schema drift?")
    return len(jobs)


def probe_remoteok() -> int:
    data = _get_json("https://remoteok.com/api")
    # First element is the legal notice header; jobs follow.
    if not isinstance(data, list) or len(data) < 2:
        raise ProbeFailure(f"response too small: {len(data) if isinstance(data, list) else 'not a list'}")
    jobs = [j for j in data if isinstance(j, dict) and j.get("id")]
    if len(jobs) < MIN_JOBS:
        raise ProbeFailure(f"only {len(jobs)} jobs")
    if not jobs[0].get("position"):
        raise ProbeFailure("first job missing 'position' — schema drift?")
    return len(jobs)


def probe_himalayas() -> int:
    data = _get_json(
        "https://himalayas.app/jobs/api",
        params={"limit": 10, "offset": 0},
    )
    jobs = data.get("jobs", []) if isinstance(data, dict) else []
    if len(jobs) < MIN_JOBS:
        raise ProbeFailure(f"only {len(jobs)} jobs")
    if not jobs[0].get("title"):
        raise ProbeFailure("first job missing 'title' — schema drift?")
    return len(jobs)


def probe_adzuna() -> int:
    """The only source that needs a key, so this also tells if the key still works."""
    app_id = os.environ.get("ADZUNA_APP_ID")
    app_key = os.environ.get("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        raise ProbeFailure("ADZUNA_APP_ID / ADZUNA_APP_KEY not set")
    data = _get_json(
        "https://api.adzuna.com/v1/api/jobs/us/search/1",
        params={
            "app_id": app_id,
            "app_key": app_key,
            "results_per_page": 10,
            "what": "software engineer",
            "category": "it-jobs",
        },
    )
    results = data.get("results", []) if isinstance(data, dict) else []
    if len(results) < MIN_JOBS:
        raise ProbeFailure(f"only {len(results)} jobs")
    if not results[0].get("title"):
        raise ProbeFailure("first job missing 'title' — schema drift?")
    return len(results)


# ── Running all checks ──

PROBES = {
    "greenhouse": probe_greenhouse,
    "lever": probe_lever,
    "ashby": probe_ashby,
    "remoteok": probe_remoteok,
    "himalayas": probe_himalayas,
    "adzuna": probe_adzuna,
}


def _run_probe_with_retry(name: str, fn, attempts: int = 2, backoff: float = 3.0):
    """Try twice, so one short hiccup does not count as broken."""
    last_err = None
    for i in range(1, attempts + 1):
        try:
            count = fn()
            return ("ok", count, None)
        except Exception as e:
            last_err = e
            if i < attempts:
                time.sleep(backoff)
    return ("fail", 0, last_err)


def main() -> int:
    """Run every check and print the results. Returns 1 when one failed, else 0."""
    print("=== Whofy source canary ===")
    results = []
    for name, fn in PROBES.items():
        status, count, err = _run_probe_with_retry(name, fn)
        results.append((name, status, count, err))
        if status == "ok":
            print(f"[OK  ] {name:<12} → {count} jobs")
        else:
            print(f"[FAIL] {name:<12} → {type(err).__name__}: {err}")

    failed = [r for r in results if r[1] == "fail"]
    print(f"\nSummary: {len(results) - len(failed)}/{len(results)} sources healthy")

    if failed:
        print("\nFailed probes:")
        for name, _, _, err in failed:
            print(f"  - {name}: {err}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
