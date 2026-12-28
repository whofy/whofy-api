import os
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from concurrent.futures import ProcessPoolExecutor
from langdetect import detect
from listings.shared.enrich import skills_by_line, merge_skills, detect_work_type, detect_experience
from listings.shared.normalize import full_text, strip_html
from listings.shared.retention import RETENTION_DAYS
from listings.shared.tech_filter import is_tech_job

# Same cutoff save_jobs enforces — imported, not re-declared, because these two
# drifted apart (28 here vs 14 there) and the gap meant every job aged 14-28
# days paid for HTML stripping, skill regex, and langdetect before storage
# threw it away seconds later.


def _is_too_old(posted_at) -> bool:
    if not posted_at:
        # Sources that don't expose a post date (Lever) — let storage decide.
        # Filtering them here would silently drop the entire source.
        return False
    cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
    if isinstance(posted_at, datetime):
        posted = posted_at
    elif isinstance(posted_at, str):
        try:
            posted = datetime.fromisoformat(posted_at.replace("Z", "+00:00"))
        except ValueError:
            return False
    else:
        return False
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=timezone.utc)
    return posted < cutoff


def _is_non_english(title: str, desc: str) -> bool:
    text = f"{title} {desc}".strip()
    if not text:
        return False
    try:
        lang = detect(text)
        return lang != "en"
    except Exception:
        return False

def process_single_job(job: dict) -> dict | None:
    """
    Enriches a raw job dictionary.
    Returns the job dict with a `filtered_reason` set when it doesn't survive
    (age/tech/lang), or None otherwise.
    """
    title = job.get("title", "")
    raw_desc = job.get("raw_description", "")
    location = job.get("location", "")

    # 1. Age filter — cheapest check, run first so old jobs never pay for
    #    HTML stripping, regex, or langdetect.
    if _is_too_old(job.get("posted_at")):
        job["filtered_reason"] = "too_old"
        if "raw_description" in job:
            del job["raw_description"]
        return job

    desc = job.get("description")
    if desc is None:
        desc = strip_html(raw_desc)

    detection_text = job.get("detection_text")
    if detection_text is None:
        detection_text = full_text(raw_desc)

    # 2. Tech Filter
    if not is_tech_job(title, desc):
        job["filtered_reason"] = "tech"
        return job

    # 3. Non-English Filter
    if _is_non_english(title, desc[:500]):
        job["filtered_reason"] = "lang"
        return job

    skill_lines = skills_by_line(title, detection_text, job.get("company", ""))

    # If the job explicitly provided work_type or experience_level, keep it, otherwise detect
    work_type = job.get("work_type") or detect_work_type(title, location, detection_text)
    exp = job.get("experience_level") or detect_experience(title, detection_text)

    job["description"] = desc
    job["required_skills"] = merge_skills(skill_lines)
    job["skill_lines"] = skill_lines  # for _drop_boilerplate_skills, which removes it
    job["work_type"] = work_type
    job["experience_level"] = exp
    job["filtered_reason"] = None
    # We already ran langdetect and it passed. Mark the job so save_jobs'
    # second-pass check short-circuits instead of re-detecting — langdetect
    # is the single most expensive call in the pipeline.
    job["lang_checked"] = True

    # Remove raw HTML to save memory in IPC transfer
    if "raw_description" in job:
        del job["raw_description"]

    return job

# A line counts as company text when this share of the company's job titles has
# it. Measured on 61 companies: introductions and legal notes are in 50-100%,
# real requirements in under 40%. Bullets are mostly requirements, so they have
# to be in nearly every job.
BOILERPLATE_SHARE = 0.5
BOILERPLATE_BULLET_SHARE = 0.9
MIN_TITLES_FOR_BOILERPLATE = 5
# A repeated line with this many skills is the team's tech stack: keep it.
TECH_STACK_SKILLS = 4


def _drop_boilerplate_skills(jobs: list[dict]) -> None:
    """Take out skills that only come from text a company puts in every job:
    Anduril's introduction mentions computer vision, its welders don't need it."""
    titles = defaultdict(set)
    titles_with_line = defaultdict(set)
    for job in jobs:
        company = (job.get("source"), job.get("company"))
        titles[company].add(job.get("title"))
        for line, _ in job["skill_lines"]:
            titles_with_line[company, line].add(job.get("title"))

    def is_boilerplate(company, line, skills) -> bool:
        total = len(titles[company])
        if total < MIN_TITLES_FOR_BOILERPLATE or len(skills) >= TECH_STACK_SKILLS:
            return False
        share = BOILERPLATE_BULLET_SHARE if line.startswith("•") else BOILERPLATE_SHARE
        return len(titles_with_line[company, line]) >= share * total

    for job in jobs:
        company = (job.get("source"), job.get("company"))
        job["required_skills"] = merge_skills(
            [(line, skills) for line, skills in job.pop("skill_lines")
             if not is_boilerplate(company, line, skills)]
        )


def process_jobs_batch(jobs: list[dict], mp_executor: ProcessPoolExecutor = None) -> dict:
    """
    Takes a list of raw jobs, processes them using ProcessPoolExecutor if large enough,
    and returns a dict of separated accepted/filtered jobs.
    """
    if not jobs:
        return {"accepted": [], "tech_filtered": 0, "lang_filtered": 0}
        
    # If the batch is small, processing synchronously is faster than pickling overhead
    if len(jobs) < 300:
        results = [process_single_job(j) for j in jobs]
    else:
        # Use a sensible max_workers for GitHub Actions (at least 2, max CPU count)
        workers = min(16, max(2, os.cpu_count() or 2))
        # Batch size for ProcessPoolExecutor to minimize IPC
        chunksize = max(1, len(jobs) // (workers * 4))
        
        if mp_executor:
            results = list(mp_executor.map(process_single_job, jobs, chunksize=chunksize))
        else:
            with ProcessPoolExecutor(max_workers=workers) as executor:
                results = list(executor.map(process_single_job, jobs, chunksize=chunksize))
            
    accepted = []
    tech_filtered = 0
    lang_filtered = 0
    too_old_filtered = 0

    for res in results:
        reason = res.get("filtered_reason")
        if reason == "tech":
            tech_filtered += 1
        elif reason == "lang":
            lang_filtered += 1
        elif reason == "too_old":
            too_old_filtered += 1
        else:
            if "filtered_reason" in res:
                del res["filtered_reason"]
            accepted.append(res)

    _drop_boilerplate_skills(accepted)

    if too_old_filtered:
        print(f"Filtered (Age): {too_old_filtered}")

    return {
        "accepted": accepted,
        "tech_filtered": tech_filtered,
        "lang_filtered": lang_filtered,
        "too_old_filtered": too_old_filtered,
    }
