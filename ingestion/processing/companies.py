"""Company lists for the sources that are read one company at a time:
Greenhouse, Lever, Ashby and Workday.

To add or remove a company for a source, edit its file in `data/companies/`. No
code change is needed. Every company has:
- `name`
- `domain`, its website, used to show its logo
- what the source needs to find its jobs: `board_token` for Greenhouse, `slug`
  for Lever and Ashby, and three web addresses for Workday
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path

import yaml

_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "companies"


@lru_cache(maxsize=None)
def load_companies(source: str) -> list[dict]:
    """The companies in data/companies/<source>.yml.

    The file is read once and everyone gets the same list, so do not change the
    returned list. A missing file, or one that is not a list, stops the run with
    a clear error.
    """
    path = _DATA_DIR / f"{source}.yml"
    if not path.exists():
        raise FileNotFoundError(f"No company list for source '{source}' at {path}")
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or []
    if not isinstance(data, list):
        raise ValueError(f"{path} must contain a YAML list, got {type(data).__name__}")
    return data


def fetch_all_companies(fetch, companies: list[dict]) -> list[dict]:
    """Call `fetch(company)` for every company, five at a time, and return all
    their jobs in one list. A company that fails is reported and skipped, so one
    broken page never stops the rest."""
    all_jobs = []
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(fetch, company): company for company in companies}
        for future in as_completed(futures):
            name = futures[future]["name"]
            try:
                jobs = future.result()
            except Exception as e:
                print(f"ERROR for {name}: {e}")
                continue
            print(f"{name}: {len(jobs)} jobs")
            all_jobs.extend(jobs)
    return all_jobs
