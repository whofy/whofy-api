"""Two checks that decide whether a job is worth keeping: its age and its language.

pipeline.py runs both on every job. storage.py checks again just before saving,
but skips the slow language check when the pipeline has already done it.

When a check can't tell, it keeps the job. Jobs without any date never get this
far: pipeline.py drops them first. The tech-job check is in
tech_filter.py.
"""
from datetime import datetime, timedelta, timezone

from langdetect import DetectorFactory, detect
from langdetect.detector_factory import init_factory

from ingestion.processing.retention import RETENTION_DAYS

# langdetect guesses with random numbers. A fixed seed gives the same answer
# for the same text every time.
DetectorFactory.seed = 0

# Load the language files now. Otherwise the first check does it, and a source that
# checks its jobs at that very moment gets "not English" for all of them.
init_factory()


def is_too_old(posted_at) -> bool:
    """True when the job was posted more than RETENTION_DAYS ago.

    Accepts a datetime or an ISO string. A missing or unreadable date gives
    False, because we can't tell how old the job is.
    """
    if isinstance(posted_at, str):
        try:
            posted_at = datetime.fromisoformat(posted_at.replace("Z", "+00:00"))
        except ValueError:
            return False
    if not isinstance(posted_at, datetime):
        return False
    # A date without a timezone means UTC, the same rule as in models/job.py.
    if posted_at.tzinfo is None:
        posted_at = posted_at.replace(tzinfo=timezone.utc)
    return posted_at < datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)


def is_non_english(title: str | None, description: str | None) -> bool:
    """True when the text looks like a language other than English.

    Reads the title and only the start of the description, because langdetect is
    slow.

    Known weak spot: a short title with no description is often misjudged. "Data
    Engineer" on its own counts as not English, so that job is dropped.
    """
    text = f"{title or ''} {(description or '')[:500]}".strip()
    if not text:
        return False
    try:
        return detect(text) != "en"
    except Exception:
        # langdetect raises an error when there are no words, only numbers or signs.
        return False
