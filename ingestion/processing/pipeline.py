"""What happens to every job between fetching and saving.

Every source ends with `clean_and_save(jobs, source)`, which:
1. drops jobs that have no posting date, are too old, not tech or not in English,
2. adds the description, skills, work type and experience level,
3. removes skills that only come from text a company puts in all its jobs,
4. hands the rest to storage.py to be saved.
"""
import os
import re
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from ingestion.processing.checks import is_non_english, is_too_old
from ingestion.processing.enrich import skills_by_line, merge_skills, detect_work_type, detect_experience
from ingestion.processing.normalize import full_text, strip_html
from ingestion.processing.storage import save_jobs
from ingestion.processing.tech_filter import is_tech_job


def process_single_job(job: dict) -> dict | None:
    """Check one job and add its details.

    Always returns the job. `filtered_reason` tells what happened to it:
    "no_date", "too_old", "tech" (not a tech job) or "lang" (not English) when it
    is dropped, and None when it is kept.

    Most sources give `raw_description` (HTML). Lever already gives the finished
    `description` and `detection_text`, so those are used as they are.
    """
    title = job.get("title", "")
    raw_desc = job.get("raw_description", "")
    location = job.get("location", "")

    # 1. Age filter — cheapest check, run first so old jobs never pay for
    #    HTML stripping, regex, or langdetect. Without a date we can't tell when
    #    the job has to go, so it is not kept either.
    if not job.get("posted_at") or is_too_old(job["posted_at"]):
        job["filtered_reason"] = "too_old" if job.get("posted_at") else "no_date"
        if "raw_description" in job:
            del job["raw_description"]
        return job

    # Two versions of the text: a short one to show, a long one to search in.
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
    if is_non_english(title, desc):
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

    # The raw HTML is big and no longer needed, so don't send it back.
    if "raw_description" in job:
        del job["raw_description"]

    return job


# A line counts as company text when this share of the company's job titles has
# it. Measured on 61 companies: introductions and legal notes are in 50-100%,
# real requirements in under 40%. Bullets are mostly requirements, so they have
# to be in nearly every job. Companies with fewer than 5 different job titles are
# left alone: too few to tell.
BOILERPLATE_SHARE = 0.5
BOILERPLATE_BULLET_SHARE = 0.9
MIN_TITLES_FOR_BOILERPLATE = 5
# A repeated line with this many skills is the team's tech stack: keep it.
TECH_STACK_SKILLS = 4
# A bullet that says what the person must know is a requirement, even when every job
# has it: "Experience with Python", "3+ years of SQL", "Strong Go skills".
_REQUIREMENT = re.compile(
    r"\b(?:experienced?|proficien\w+|fluen\w+|expertise|knowledge|familiar\w*|skills?|skilled)\s+(?:in|with|of|using)\b"
    r"|\b\d+\+?\s*(?:years?|yrs?)\s+(?:in|with|of|using|experience)\b"
    r"|\b(?:experience|expertise|knowledge|skills)[.;]?$",
    re.IGNORECASE,
)


def _drop_boilerplate_skills(jobs: list[dict]) -> None:
    """Take out skills that only come from text a company puts in every job:
    Anduril's introduction mentions computer vision, its welders don't need it.

    Changes the jobs in place. It needs all jobs of a company together, so it
    can't be part of process_single_job."""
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
        bullet = line.startswith("•")
        if bullet and _REQUIREMENT.search(line):
            return False
        share = BOILERPLATE_BULLET_SHARE if bullet else BOILERPLATE_SHARE
        return len(titles_with_line[company, line]) >= share * total

    for job in jobs:
        company = (job.get("source"), job.get("company"))
        job["required_skills"] = merge_skills(
            [(line, skills) for line, skills in job.pop("skill_lines")
             if not is_boilerplate(company, line, skills)]
        )


def process_jobs_batch(jobs: list[dict], mp_executor: ProcessPoolExecutor = None) -> dict:
    """Run process_single_job on every job. Returns the accepted jobs and how many
    were dropped for each reason.

    A big batch is spread over several processes, because this is heavy work for
    the processor and threads would not make it faster. `mp_executor` is the
    group of processes that all sources share in a full run.
    """
    if not jobs:
        return {"accepted": [], "tech_filtered": 0, "lang_filtered": 0, "too_old_filtered": 0, "no_date_filtered": 0}
        
    # For a small batch, sending the jobs to other processes costs more than it saves.
    if len(jobs) < 300:
        results = [process_single_job(j) for j in jobs]
    else:
        # Use a sensible max_workers for GitHub Actions (at least 2, max CPU count)
        workers = min(16, max(2, os.cpu_count() or 2))
        # Send the jobs in groups: one at a time would be slow.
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
    no_date_filtered = 0

    for res in results:
        reason = res.get("filtered_reason")
        if reason == "tech":
            tech_filtered += 1
        elif reason == "lang":
            lang_filtered += 1
        elif reason == "too_old":
            too_old_filtered += 1
        elif reason == "no_date":
            no_date_filtered += 1
        else:
            if "filtered_reason" in res:
                del res["filtered_reason"]
            accepted.append(res)

    _drop_boilerplate_skills(accepted)

    return {
        "accepted": accepted,
        "tech_filtered": tech_filtered,
        "lang_filtered": lang_filtered,
        "too_old_filtered": too_old_filtered,
        "no_date_filtered": no_date_filtered,
    }


def clean_and_save(jobs: list[dict], source: str, mp_executor: ProcessPoolExecutor = None) -> None:
    """The last step of every source: filter the fetched jobs, add their details
    and save them. `source` is the id used in public.job_sources, like "lever".

    Raises an error when nothing was saved: then the source is down or changed its
    format. Only when all its jobs are too old it still works, it just has no new ones."""
    print(f"Total jobs fetched: {len(jobs)}")
    batch = process_jobs_batch(jobs, mp_executor=mp_executor)
    accepted = batch["accepted"]
    print(
        f"Accepted {len(accepted)}. Dropped: {batch['no_date_filtered']} without a date, "
        f"{batch['too_old_filtered']} too old, "
        f"{batch['tech_filtered']} not tech, {batch['lang_filtered']} not English"
    )
    saved = save_jobs(accepted, source=source)
    print(f"Saved to database: {saved}")
    only_old_jobs = jobs and batch["too_old_filtered"] == len(jobs)
    if saved["upserted"] + saved["modified"] == 0 and not only_old_jobs:
        raise RuntimeError(f"no jobs saved ({len(jobs)} fetched, {len(accepted)} accepted)")
