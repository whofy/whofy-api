"""Checks that decide whether a job is worth keeping. The tech-job check is in
tech_filter.py."""
from datetime import datetime, timedelta, timezone

from langdetect import DetectorFactory, detect

from ingestion.processing.retention import RETENTION_DAYS

# langdetect guesses with random numbers. A fixed seed gives the same answer
# for the same text every time.
DetectorFactory.seed = 0


def is_too_old(posted_at) -> bool:
    """True when the job was posted before the retention window. Accepts a
    datetime or an ISO string. Unknown dates are kept: Lever has none."""
    if isinstance(posted_at, str):
        try:
            posted_at = datetime.fromisoformat(posted_at.replace("Z", "+00:00"))
        except ValueError:
            return False
    if not isinstance(posted_at, datetime):
        return False
    if posted_at.tzinfo is None:
        posted_at = posted_at.replace(tzinfo=timezone.utc)
    return posted_at < datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)


def is_non_english(title: str | None, description: str | None) -> bool:
    """Looks at the title and the start of the description. Text it can't
    judge is kept."""
    text = f"{title or ''} {(description or '')[:500]}".strip()
    if not text:
        return False
    try:
        return detect(text) != "en"
    except Exception:
        return False
