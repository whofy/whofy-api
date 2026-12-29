"""Starts the Whofy API and connects all its parts. Render runs this file:
    uvicorn main:app

To run it on a laptop, at http://localhost:8000:
    uv run uvicorn main:app --reload

The endpoints themselves are in the folders api, resume and chatbot. Only the two
health checks are here.
"""
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from config.settings import settings
from db.postgres import close_pool, fetch_one

from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from api.limiter import limiter

from api.jobs import router as jobs_router
from api.saved_jobs import router as saved_jobs_router
from api.account import router as account_router
from resume.resume import router as resume_router
from chatbot.router import router as chat_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """What happens around the life of the API: before `yield` when it starts, after
    it when it stops. Here only the database connections are closed."""
    yield
    close_pool()


app = FastAPI(title="Whofy API", lifespan=lifespan)

# Each router brings the endpoints of one file.
app.include_router(jobs_router)
app.include_router(saved_jobs_router)
app.include_router(account_router)
app.include_router(resume_router)
app.include_router(chat_router)

# Request limits: over a limit, the visitor gets error 429.
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Send bigger answers compressed, so job lists arrive faster.
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Browsers let only these websites use the API (CORS).
#
# Strip whitespace and drop empties: CORS_ORIGINS is a comma-separated env var,
# and a natural "a.com, b.com" would otherwise yield " b.com", which matches no
# browser Origin header and fails silently.
origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    """Is the API awake? Checks nothing else, so it is quick and has no limit. Render
    uses it, and so does the job that keeps the free server awake."""
    return {"status": "ok"}


@app.get("/api/ready")
@limiter.limit("10/minute")
def ready(request: Request):
    """Readiness probe: pings each critical dependency and reports which
    ones are reachable. Returns 200 when all dependencies are up, 503 when
    any check fails so uptime tooling and deployment platforms can react."""
    checks: dict[str, str] = {}

    # Public endpoint: report only the kind of error, since the full message can
    # contain the database's address and user name.
    try:
        fetch_one("select 1")
        checks["database"] = "ok"
    except Exception as e:
        checks["database"] = f"fail: {type(e).__name__}"

    try:
        jwks_url = settings.supabase_jwks_url
        if not jwks_url:
            checks["supabase_auth"] = "fail: SUPABASE_URL not configured"
        else:
            resp = httpx.get(jwks_url, timeout=10)
            checks["supabase_auth"] = "ok" if resp.status_code == 200 else f"fail: status {resp.status_code}"
    except Exception as e:
        checks["supabase_auth"] = f"fail: {type(e).__name__}"

    all_ok = all(v == "ok" for v in checks.values())
    body = {"status": "ready" if all_ok else "not_ready", "checks": checks}
    return JSONResponse(status_code=200 if all_ok else 503, content=body)
