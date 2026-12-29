from datetime import datetime, timezone
from typing import List, Literal, Optional
from uuid import UUID
from pydantic import BaseModel, Field, field_validator


class Job(BaseModel):
    """A job ready to be stored. Mirrors the columns of public.jobs that
    ingestion fills in; Postgres generates id and search_vector itself."""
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

    # Filled in during enrichment, before saving.
    work_type: Literal["Remote", "Hybrid", "On-site"]
    experience_level: str = Field(min_length=1)
    required_skills: List[str]

    posted_at: Optional[datetime] = None
    added_at: datetime
    last_seen_at: datetime

    # `posted_at` is included so an empty string from a source that couldn't
    # parse its own date lands as None (undated) rather than failing validation
    # and dropping the whole job.
    @field_validator("company_domain", "description", "logo_url", "posted_at", mode="before")
    @classmethod
    def normalize_optional_strings(cls, v):
        if v == "" or (isinstance(v, str) and not v.strip()):
            return None
        return v

    # A date without a timezone means UTC. Postgres would otherwise read it in
    # the connection's own timezone.
    @field_validator("posted_at", "added_at", "last_seen_at")
    @classmethod
    def assume_utc(cls, v):
        if v is not None and v.tzinfo is None:
            return v.replace(tzinfo=timezone.utc)
        return v
