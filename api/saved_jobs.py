"""The endpoints for saving jobs. Only for signed-in users.

Every query has the user's id in it, taken from the checked login token. So one
user can never see or remove what another user saved.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from psycopg.errors import ForeignKeyViolation
from pydantic import BaseModel

from db.postgres import fetch_all, fetch_one
from api.auth import get_current_user
from api.jobs import parse_job_id, serialize_job
from api.limiter import limiter

router = APIRouter()


class SaveJobRequest(BaseModel):
    job_id: str


@router.post("/api/saved-jobs")
@limiter.limit("30/minute")
def save_job(req: SaveJobRequest, request: Request, user_id: str = Depends(get_current_user)):
    """Save a job. Saving it again is fine and changes nothing."""
    # One query does it all: look up the job, save it, and tell which of the two
    # happened. Two rows for the same user and job are impossible in the database.
    try:
        result = fetch_one(
            """
            with job as (
              select id from public.jobs where id = %(job)s
            ), saved as (
              insert into public.saved_jobs (user_id, job_id)
              select %(user)s, id from job
              on conflict (user_id, job_id) do nothing
              returning id
            )
            select exists (select 1 from job) as job_exists, exists (select 1 from saved) as is_new
            """,
            {"user": user_id, "job": parse_job_id(req.job_id)},
        )
    except ForeignKeyViolation as e:
        if e.diag.constraint_name == "saved_jobs_user_id_fkey":
            # The token is still valid but the account behind it was deleted.
            raise HTTPException(status_code=401, detail="Account not found")
        # The job was deleted at the very moment of saving.
        raise HTTPException(status_code=404, detail="Job not found")
    if not result["job_exists"]:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "saved" if result["is_new"] else "already_saved"}


@router.delete("/api/saved-jobs/{job_id}")
@limiter.limit("30/minute")
def unsave_job(job_id: str, request: Request, user_id: str = Depends(get_current_user)):
    """Remove a job from the user's list. The job itself stays."""
    removed = fetch_one(
        "delete from public.saved_jobs where user_id = %s and job_id = %s returning id",
        (user_id, parse_job_id(job_id)),
    )
    if not removed:
        raise HTTPException(status_code=404, detail="Saved job not found")
    return {"status": "removed"}


@router.get("/api/saved-jobs")
@limiter.limit("30/minute")
def get_saved_jobs(
    request: Request,
    user_id: str = Depends(get_current_user),
    limit: int = Query(50, ge=1, le=200),
    skip: int = Query(0, ge=0),
):
    """The user's saved jobs, last saved first. A job that got too old or is no
    longer listed stays here with `expired` set to true."""
    total = fetch_one(
        "select count(*) as total from public.saved_jobs where user_id = %s", (user_id,)
    )["total"]
    rows = fetch_all(
        """
        select j.*, s.saved_at
        from public.saved_jobs s
        join public.jobs j on j.id = s.job_id
        where s.user_id = %s
        order by s.saved_at desc, s.id
        limit %s offset %s
        """,
        (user_id, limit, skip),
    )
    jobs = [
        {
            **serialize_job(row),
            "savedAt": row["saved_at"].isoformat(),
            "expired": row["expired_at"] is not None,
        }
        for row in rows
    ]
    return {"jobs": jobs, "total": total, "skip": skip, "limit": limit}


@router.get("/api/saved-jobs/ids")
@limiter.limit("30/minute")
def get_saved_job_ids(request: Request, user_id: str = Depends(get_current_user)):
    """Only the ids, so the website can show which jobs in a list are saved."""
    rows = fetch_all(
        "select job_id from public.saved_jobs where user_id = %s limit 1000", (user_id,)
    )
    return [str(row["job_id"]) for row in rows]
