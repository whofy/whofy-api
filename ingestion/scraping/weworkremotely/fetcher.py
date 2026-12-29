import warnings
from email.utils import parsedate_to_datetime

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from ingestion.processing.checks import is_too_old
from ingestion.processing.pipeline import clean_and_save
from ingestion.processing.retention import RETENTION_DAYS

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

RSS_URL = "https://weworkremotely.com/remote-jobs.rss"

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}


def _parse_title(raw_title: str) -> tuple[str, str]:
    if ":" in raw_title:
        company, title = raw_title.split(":", 1)
        return company.strip(), title.strip()
    return "", raw_title.strip()


def _parse_date(item) -> str:
    pub_date = item.find("pubDate")
    if not pub_date:
        return ""
    try:
        dt = parsedate_to_datetime(pub_date.text)
        return dt.isoformat()
    except (ValueError, TypeError):
        return ""


def _make_source_id(link: str) -> str:
    slug = link.rstrip("/").rsplit("/", 1)[-1] if link else ""
    return f"wwr_{slug}"


def fetch_wwr_jobs() -> list[dict]:
    try:
        resp = requests.get(RSS_URL, headers=HEADERS, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"  Error fetching We Work Remotely RSS: {e}")
        return []

    soup = BeautifulSoup(resp.text, "xml")
    items = soup.find_all("item")
    if not items:
        return []

    print(f"  -> {len(items)} items in RSS feed")

    normalized = []
    skipped_old = 0

    for item in items:
        raw_title = item.find("title")
        if not raw_title:
            continue

        company, title = _parse_title(raw_title.text)
        posted_at = _parse_date(item)

        if not posted_at or is_too_old(posted_at):
            skipped_old += 1
            continue

        link_tag = item.find("link")
        link = link_tag.text.strip() if link_tag else ""

        guid_tag = item.find("guid")
        guid = guid_tag.text.strip() if guid_tag else link

        region_tag = item.find("region")
        location = region_tag.text.strip() if region_tag else "Remote"

        desc_tag = item.find("description")
        raw_description = desc_tag.text if desc_tag else ""

        normalized.append({
            "source": "weworkremotely",
            "source_job_id": _make_source_id(guid or link),
            "title": title,
            "company": company,
            "location": location,
            "raw_description": raw_description,
            "apply_url": link,
            "posted_at": posted_at,
            "work_type": "Remote",  # WWR is a remote-only board — always Remote
        })

    if skipped_old:
        print(f"  -> {skipped_old} jobs skipped (older than {RETENTION_DAYS} days)")

    return normalized


def main(mp_executor=None):
    clean_and_save(fetch_wwr_jobs(), "weworkremotely", mp_executor)


if __name__ == "__main__":
    main()
