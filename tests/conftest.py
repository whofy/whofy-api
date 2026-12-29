"""
Shared pytest fixtures for whofy-api tests.

Every test that needs a DB, auth, or an API client should pull the fixtures
from here rather than building them inline.

Key design notes:
  - FastAPI `Depends(get_current_user)` captures the function reference at
    router-definition time, so monkeypatching the module attribute is
    ineffective for that path. We use `app.dependency_overrides` instead.
  - Nothing is mocked below the API: `pg` is a real, throwaway Postgres built
    from supabase/migrations, and the app talks to it like it does to Supabase.
"""
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pgserver
import psycopg
import pytest
from psycopg.rows import dict_row
from datetime import datetime, timezone
from fastapi.testclient import TestClient


from db.postgres import close_pool
from ingestion.processing.storage import _tokenize_location

_MIGRATIONS = Path(__file__).parent.parent / "supabase" / "migrations"

TEST_USER_ID = "11111111-1111-1111-1111-111111111111"


# ─────────────────────────────────────────────────────────────
# Database fixtures — one real Postgres, emptied before each test
# ─────────────────────────────────────────────────────────────

# What Supabase provides before our migrations run: its login table and the
# roles that the browser and the server use.
_SUPABASE_STUB = """
create role anon;
create role authenticated;
create role service_role bypassrls;
create schema auth;
create table auth.users (
  id uuid primary key, email text, raw_user_meta_data jsonb,
  raw_app_meta_data jsonb, created_at timestamptz default now()
);
create function auth.uid() returns uuid language sql stable as 'select null::uuid';
"""


@pytest.fixture(scope="session")
def _postgres_url(tmp_path_factory):
    """A real, throwaway Postgres on this machine, built from the same SQL
    files that built the Supabase tables. Started once per test run."""
    server = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
    url = server.get_uri()
    with psycopg.connect(url) as conn:
        conn.execute(_SUPABASE_STUB)
        for path in sorted(_MIGRATIONS.glob("*.sql")):
            conn.execute(path.read_text(encoding="utf-8"))
    yield url
    server.cleanup()


@pytest.fixture
def pg(_postgres_url, monkeypatch):
    """Connection to the empty test database, which ingestion code also uses."""
    monkeypatch.setattr("config.settings.settings.database_url", _postgres_url)
    close_pool()  # drop any pool that points at another database
    with psycopg.connect(_postgres_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(
            "truncate public.jobs, public.users, public.saved_jobs, public.ingestion_rejections, auth.users"
        )
        yield conn
    close_pool()


@pytest.fixture
def add_user(pg):
    """Create an account the way Supabase does; our trigger fills public.users."""
    def _add(user_id=TEST_USER_ID, email="test@example.com"):
        pg.execute("insert into auth.users (id, email) values (%s, %s)", (user_id, email))
        return user_id
    return _add


@pytest.fixture
def save_during(pg, _postgres_url, add_user):
    """Run `work` while somebody is halfway through saving a job. The save is
    finished as soon as `work` waits for it. Returns what `work` returns."""
    def _run(job_id, work):
        user = add_user()
        with ThreadPoolExecutor(1) as pool, psycopg.connect(_postgres_url) as saver:
            saver.execute("insert into public.saved_jobs (user_id, job_id) values (%s, %s)", (user, job_id))
            result = pool.submit(work)
            waiting = "select count(*) as n from pg_stat_activity where wait_event_type = 'Lock'"
            give_up = time.monotonic() + 10
            while not result.done() and not pg.execute(waiting).fetchone()["n"] and time.monotonic() < give_up:
                time.sleep(0.02)
            saver.commit()
            return result.result(timeout=10)
    return _run


# ─────────────────────────────────────────────────────────────
# FastAPI test client (with mocked auth via dependency_overrides)
# ─────────────────────────────────────────────────────────────

@pytest.fixture
def client(pg):
    """TestClient on the test database, auth stubbed via dependency_overrides, limiter disabled."""
    from main import app
    from api.auth import get_current_user
    from api.limiter import limiter

    # Depends() captures function refs at router-definition time — use dependency_overrides
    app.dependency_overrides[get_current_user] = lambda: TEST_USER_ID

    # Also stub the limiter's inline import of get_current_user
    import api.auth as auth_module
    original_gcu = auth_module.get_current_user
    auth_module.get_current_user = lambda request=None: TEST_USER_ID

    was_enabled = limiter.enabled
    limiter.enabled = False
    try:
        with TestClient(app) as c:
            yield c
    finally:
        limiter.enabled = was_enabled
        auth_module.get_current_user = original_gcu
        app.dependency_overrides.clear()


@pytest.fixture
def unauth_client(pg):
    """TestClient with NO auth override — for tests that verify 401 behavior."""
    from main import app
    from api.limiter import limiter

    was_enabled = limiter.enabled
    limiter.enabled = False
    try:
        with TestClient(app) as c:
            yield c
    finally:
        limiter.enabled = was_enabled


@pytest.fixture
def auth_headers():
    """Bearer header — content is irrelevant when the `client` fixture is active."""
    return {"Authorization": "Bearer test-token"}


# ─────────────────────────────────────────────────────────────
# External-service stubs
# ─────────────────────────────────────────────────────────────

@pytest.fixture
def mock_groq_chat(monkeypatch):
    """Stub the chatbot Groq call so tests never touch the real API."""
    async def _fake_response(message, history):
        return f"Mock reply to: {message[:40]}"

    # get_chat_response is imported by name into chatbot.router — patch at that site
    monkeypatch.setattr("chatbot.router.get_chat_response", _fake_response)


@pytest.fixture
def rate_limited_client_fresh(pg, mock_groq_chat):
    """
    Same as `client` but with SlowAPI enabled and its in-process counter
    reset — for testing rate-limit enforcement in isolation.
    """
    from main import app
    from api.auth import get_current_user
    from api.limiter import limiter
    import api.auth as auth_module

    app.dependency_overrides[get_current_user] = lambda: TEST_USER_ID

    # SlowAPI's key function calls get_current_user inline to derive per-user buckets
    original_gcu = auth_module.get_current_user
    auth_module.get_current_user = lambda request=None: TEST_USER_ID

    # Reset the in-process SlowAPI storage so this test starts with a clean bucket
    if hasattr(limiter, "_storage") and hasattr(limiter._storage, "storage"):
        limiter._storage.storage.clear()
    elif hasattr(limiter, "reset"):
        limiter.reset()

    try:
        with TestClient(app) as c:
            yield c
    finally:
        auth_module.get_current_user = original_gcu
        app.dependency_overrides.clear()


# ─────────────────────────────────────────────────────────────
# Data-factory fixtures
# ─────────────────────────────────────────────────────────────

@pytest.fixture
def seed_job(pg):
    """Returns a function that inserts a job and returns its id as text.
    Override any column by name."""
    count = 0

    def _seed(**overrides):
        nonlocal count
        count += 1
        now = datetime.now(timezone.utc)
        job = {
            "source_id": "greenhouse",
            "source_job_id": f"gh_{count}",
            "title": "Senior Software Engineer",
            "company": "Test Co",
            "company_domain": "test.co",
            "location": "Bengaluru, India",
            "apply_url": "https://example.com/apply",
            "description": "Great role.",
            "required_skills": ["Python", "React"],
            "work_type": "Remote",
            "experience_level": "Senior",
            "posted_at": now,
            "added_at": now,
            **overrides,
        }
        job.setdefault("location_tokens", _tokenize_location(job["location"]))
        columns = ", ".join(job)
        values = ", ".join(f"%({c})s" for c in job)
        row = pg.execute(f"insert into public.jobs ({columns}) values ({values}) returning id", job)
        return str(row.fetchone()["id"])
    return _seed
