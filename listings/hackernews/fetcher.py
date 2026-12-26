import re
import time
import requests
import html
from datetime import datetime, timezone

from listings.shared.pipeline import process_jobs_batch
from listings.shared.storage import save_jobs

ALGOLIA_API = "https://hn.algolia.com/api/v1/search_by_date"
FIREBASE_ITEM = "https://hacker-news.firebaseio.com/v0/item/{id}.json"
BATCH_SIZE = 20
REQUEST_DELAY = 0.3

HEADERS = {
    "User-Agent": "Whofy Job Aggregator (contact: whofyteam@gmail.com)"
}


def _find_latest_thread() -> dict | None:
    params = {
        "query": '"Ask HN: Who is hiring"',
        "tags": "ask_hn",
        "hitsPerPage": 5,
        "numericFilters": "created_at_i>1704067200",
    }
    try:
        resp = requests.get(ALGOLIA_API, params=params, headers=HEADERS, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"  Error searching Algolia: {e}")
        return None

    hits = resp.json().get("hits", [])
    who_hiring = [
        h for h in hits
        if re.match(r"Ask HN: Who is hiring\??\s*\(", h.get("title", ""))
    ]
    if not who_hiring:
        return None

    who_hiring.sort(key=lambda h: h.get("created_at_i", 0), reverse=True)
    latest = who_hiring[0]
    return {
        "id": int(latest["objectID"]),
        "title": latest.get("title", ""),
        "created_at": latest.get("created_at", ""),
    }


def _fetch_thread_kids(thread_id: int) -> list[int]:
    url = FIREBASE_ITEM.format(id=thread_id)
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
        resp.raise_for_status()
        return resp.json().get("kids", [])
    except requests.RequestException as e:
        print(f"  Error fetching thread: {e}")
        return []


def _fetch_comment(comment_id: int) -> dict | None:
    url = FIREBASE_ITEM.format(id=comment_id)
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        if data and data.get("type") == "comment" and not data.get("deleted") and not data.get("dead"):
            return data
    except requests.RequestException:
        pass
    return None


def _parse_header(text: str) -> dict:
    first_line = text.split("\n")[0].strip()
    first_line = re.sub(r"<[^>]+>", "", first_line).strip()
    first_line = html.unescape(first_line)

    parts = re.split(r"\s*\|\s*", first_line)

    company = parts[0].strip() if len(parts) >= 1 else ""
    title = parts[1].strip() if len(parts) >= 2 else ""
    
    company_domain = ""
    url_match = re.search(r"https?://(?:www\.)?([^\s/]+)", company)
    if url_match:
        company_domain = url_match.group(1)
        company = re.sub(r"https?://[^\s]+", "", company).strip()
        
    company = re.sub(r"\W+$", "", company).strip()
    location = ""
    work_type = ""

    for part in parts[2:]:
        p = part.strip().lower()
        if any(kw in p for kw in ["remote", "hybrid", "onsite", "on-site", "in-office"]):
            if "remote" in p:
                work_type = "Remote"
            elif "hybrid" in p:
                work_type = "Hybrid"
            else:
                work_type = "On-site"
            if not location:
                location = part.strip()
        elif not location and len(part.strip()) > 1:
            location = part.strip()

    if not location:
        location = "Not specified"

    return {
        "company": company,
        "company_domain": company_domain if company_domain else None,
        "title": title,
        "location": location,
        "work_type": work_type,
    }


def fetch_hn_jobs(thread_id: int, thread_date: str) -> list[dict]:
    kids = _fetch_thread_kids(thread_id)
    if not kids:
        return []

    print(f"  -> {len(kids)} top-level comments to process")

    all_jobs = []

    for i in range(0, len(kids), BATCH_SIZE):
        batch = kids[i:i + BATCH_SIZE]
        for comment_id in batch:
            comment = _fetch_comment(comment_id)
            if not comment:
                continue

            text = comment.get("text", "")
            if not text or len(text) < 50:
                continue

            header = _parse_header(text)
            if not header["company"] or not header["title"]:
                continue

            job = {
                "source": "hackernews",
                "source_job_id": f"hn_{comment_id}",
                "title": header["title"],
                "company": header["company"],
                "company_domain": header.get("company_domain", ""),
                "location": header["location"],
                "raw_description": text,  # HN comment HTML — stripped by process_jobs_batch
                "apply_url": f"https://news.ycombinator.com/item?id={comment_id}",
                "posted_at": datetime.fromisoformat(thread_date.replace("Z", "+00:00")) if thread_date else None,
            }
            # Preserve provider-parsed work_type (from the HN header format) if present
            if header.get("work_type"):
                job["work_type"] = header["work_type"]
            all_jobs.append(job)

            time.sleep(REQUEST_DELAY)

        if (i + BATCH_SIZE) % 100 == 0:
            print(f"  ... processed {min(i + BATCH_SIZE, len(kids))}/{len(kids)} comments")

    return all_jobs


def main(mp_executor=None):
    print("Finding latest HN 'Who is hiring?' thread...")
    thread = _find_latest_thread()
    if not thread:
        print("No thread found.")
        return

    print(f"  Found: {thread['title']} (ID: {thread['id']})")

    print("Fetching jobs...")
    all_jobs = fetch_hn_jobs(thread["id"], thread["created_at"])
    print(f"Total jobs parsed: {len(all_jobs)}")

    print("Running process_jobs_batch (enrichment + filtering)...")
    batch_result = process_jobs_batch(all_jobs, mp_executor=mp_executor)
    accepted_jobs = batch_result["accepted"]
    tech_filtered = batch_result["tech_filtered"]
    lang_filtered = batch_result["lang_filtered"]
    print(f"After MP enrichment/filter: {len(accepted_jobs)} accepted")
    print(f"Filtered (Tech): {tech_filtered}")
    print(f"Filtered (Lang): {lang_filtered}")

    if accepted_jobs:
        result = save_jobs(accepted_jobs, source="hackernews")
        result["tech_filtered"] = tech_filtered
        result["non_english_skipped"] = lang_filtered
        print(f"Saved to database: {result}")
    else:
        print("No jobs to save.")


if __name__ == "__main__":
    main()
