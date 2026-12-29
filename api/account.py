"""The endpoint that deletes a user's account.

Signing up, signing in and changing a password go straight from the website to
Supabase. Deleting an account can't, because it needs Supabase's secret admin
key (service_role), and that key must never reach a browser. So it is done here.
"""
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from config.settings import settings
from api.auth import get_current_user
from api.limiter import limiter

router = APIRouter()


def _delete_supabase_user(user_id: str) -> None:
    """Delete the auth user via the Supabase Admin API (service_role key).

    Anything other than "deleted" or "already gone" is an error, so the user is
    never told the account is gone while it is not."""
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=500,
            detail="Account deletion is not configured (missing Supabase service role key)",
        )

    url = f"{settings.supabase_url.rstrip('/')}/auth/v1/admin/users/{user_id}"
    headers = {
        "Authorization": f"Bearer {settings.supabase_service_role_key}",
        "apikey": settings.supabase_service_role_key,
    }
    resp = httpx.delete(url, headers=headers, timeout=10)

    # 200/204 = deleted; 404 = already gone, treat as success (idempotent).
    if resp.status_code not in (200, 204, 404):
        raise HTTPException(
            status_code=502,
            detail=f"Failed to delete auth user (Supabase returned {resp.status_code})",
        )


@router.delete("/api/account")
@limiter.limit("5/minute")
def delete_account(request: Request, user_id: str = Depends(get_current_user)):
    """Permanently delete the current user. Deleting the Supabase login also
    deletes their public.users row and saved jobs (on delete cascade), so there
    is no halfway state. Irreversible.

    The account is the one in the checked login token. There is no way to name
    another one, so nobody can delete someone else's account."""
    _delete_supabase_user(user_id)
    return {"status": "deleted"}
