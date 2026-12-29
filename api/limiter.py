"""Limits how often one person can call our API, so nobody can overload it or use
up our free AI quota.

An endpoint gets a limit with one line above it:
    @limiter.limit("30/minute")
Over the limit, the answer is error 429. main.py connects this to the app.

The limit on our own calls to job sources is in ingestion/processing/rate_limiter.py.
"""
from slowapi import Limiter
from slowapi.util import get_remote_address
from fastapi import Request, HTTPException

def get_user_or_ip(request: Request) -> str:
    """
    Who a request is counted for: the user when a valid login token is sent,
    otherwise the visitor's IP address.

    Known weak spot: on Render a visitor can fake the IP address and so get
    around the limit.

    get_current_user memoizes its result on request.state, so on endpoints that
    also declare Depends(get_current_user) the token is verified once per
    request, not once here and again there.
    """
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        # Imported here, not at the top: the tests replace get_current_user, and only
        # an import at this point picks up the replacement.
        from api.auth import get_current_user
        try:
            user_id = get_current_user(request)
            return f"user:{user_id}"
        except HTTPException:
            # Reject invalid tokens immediately before they consume rate limit slots
            raise
    
    return get_remote_address(request)

# NOTE: The counts are kept in the memory of the server, so a restart sets them back
# to zero. This works because we run one server process. With more processes, each
# would count on its own, and we would need a shared store such as Redis.
limiter = Limiter(key_func=get_user_or_ip)
