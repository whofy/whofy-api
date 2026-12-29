"""Tests for the /api/ready readiness probe."""
import httpx
import pytest


@pytest.fixture
def ready(unauth_client, monkeypatch):
    """Call /api/ready with Supabase Auth answering `auth` (a status or an error)."""
    monkeypatch.setattr("config.settings.settings.supabase_url", "https://project.test")

    def _ready(auth=200):
        def _get(url, **kwargs):
            if isinstance(auth, Exception):
                raise auth
            return httpx.Response(auth)
        monkeypatch.setattr("main.httpx.get", _get)
        response = unauth_client.get("/api/ready")
        return response.status_code, response.json()
    return _ready


def test_ready_when_everything_is_up(ready):
    assert ready() == (200, {"status": "ready", "checks": {"database": "ok", "supabase_auth": "ok"}})


def test_not_ready_when_auth_is_down(ready):
    code, body = ready(httpx.ConnectError("unreachable"))
    assert (code, body["status"]) == (503, "not_ready")
    assert body["checks"] == {"database": "ok", "supabase_auth": "fail: ConnectError"}
    assert ready(500)[1]["checks"]["supabase_auth"] == "fail: status 500"


def test_database_error_is_reported_without_details(ready, monkeypatch):
    """The endpoint is public, and the full error can name the server and user."""
    def _broken(*args):
        raise ConnectionError("host=secret-host user=postgres")
    monkeypatch.setattr("main.fetch_one", _broken)
    code, body = ready()
    assert code == 503
    assert body["checks"]["database"] == "fail: ConnectionError"
