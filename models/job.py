"""The shape every job must have before it is saved.

ingestion/processing/storage.py checks each job against `Job`. A job that does
not fit is not saved in public.jobs. It goes to public.ingestion_rejections
with the error, and the other jobs carry on.
"""
from datetime import datetime, timezone
from typing import List, Literal, Optional
from uuid import UUID
from pydantic import BaseModel, Field, field_validator


class Job(BaseModel):
    """A job ready to be stored. Mirrors the columns of public.jobs that
    ingestion fills in; Postgres generates id and search_vector itself."""

    # Which source it came from, and that source's own id for the job. Together
    # they identify a job: saving the same pair again updates the stored job.
    source_id: str = Field(min_length=1)
    source_job_id: str = Field(min_length=1)

    # Cross-source dedup key, a hash of company + title + location. The same
    # real-world job on two sources gets the same value.
    # Consumed by maintenance/dedupe_jobs.py.
    canonical_fingerprint: Optional[UUID] = None

    title: str = Field(min_length=1)
    company: str = Field(min_length=1)
    # Real company domain, for sources that know it. Used to build a favicon URL.
    company_domain: Optional[str] = None
    # Direct logo URL, for sources that provide one. Wins over company_domain.
    logo_url: Optional[str] = None
    location: str = Field(min_length=1)
    # Lowercase pieces of `location` ("Bengaluru, India" -> bengaluru, india).
    # Powers the indexed location filter.
    location_tokens: List[str] = Field(default_factory=list)
    apply_url: str = Field(min_length=1)
    description: Optional[str] = None

    # Enrichment fields (filled in before saving).
    work_type: Literal["Remote", "Hybrid", "On-site"]
    # Internship, Entry Level, Junior, Mid Level or Senior.
    experience_level: str = Field(min_length=1)
    required_skills: List[str]

    # When the company posted it. None when the source gives no usable date.
    posted_at: Optional[datetime] = None
    # When we first saved it. Later runs do not change it.
    added_at: datetime
    # The last run in which the source still listed it. Cleanup removes jobs not
    # seen for RETENTION_DAYS, unless somebody saved them.
    last_seen_at: datetime

    @field_validator("company_domain", "description", "logo_url", "posted_at", mode="before")
    @classmethod
    def normalize_optional_strings(cls, v):
        """Turn blank text into None. `posted_at` is included so an empty string
        from a source that couldn't parse its own date lands as None (undated)
        rather than failing validation and dropping the whole job."""
        if v == "" or (isinstance(v, str) and not v.strip()):
            return None
        return v

    @field_validator("posted_at", "added_at", "last_seen_at")
    @classmethod
    def assume_utc(cls, v):
        """A date without a timezone means UTC. Postgres would otherwise read it
        in the connection's own timezone."""
        if v is not None and v.tzinfo is None:
            return v.replace(tzinfo=timezone.utc)
        return v
