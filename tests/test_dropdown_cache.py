"""Tests for the short-TTL dropdown cache (F-16).

Guards:
  - After caching, adding a new row does NOT show up until TTL expires
    (proves the second call was served from cache).
  - Cache expires after TTL and fresh DB result comes through.
  - Each endpoint has its own cache slot.
"""
import time

import pytest


@pytest.fixture(autouse=True)
def _clear_cache():
    from fetch_api import jobs as jobs_mod
    jobs_mod._DROPDOWN_CACHE.clear()
    yield
    jobs_mod._DROPDOWN_CACHE.clear()


def test_locations_second_call_returns_cached(client, seed_job):
    seed_job(location="Bengaluru, India")
    r1 = client.get("/api/locations").json()
    assert "Bengaluru, India" in r1

    seed_job(location="Mumbai, India")
    r2 = client.get("/api/locations").json()
    assert "Mumbai, India" not in r2, "cache miss: fresh location leaked through"


def test_sources_second_call_returns_cached(client, seed_job):
    seed_job(source_id="greenhouse")
    r1 = client.get("/api/sources").json()
    assert r1 == ["greenhouse"]

    seed_job(source_id="lever")
    r2 = client.get("/api/sources").json()
    assert r2 == ["greenhouse"], f"expected stale, got {r2}"


def test_cache_expires_after_ttl_and_returns_fresh_data(client, seed_job, monkeypatch):
    from fetch_api import jobs as jobs_mod
    monkeypatch.setattr(jobs_mod, "_DROPDOWN_TTL_SECONDS", 0)

    seed_job(source_id="greenhouse")
    client.get("/api/sources")

    seed_job(source_id="lever")
    time.sleep(0.01)

    r2 = client.get("/api/sources").json()
    assert "lever" in r2, f"TTL=0 should force refetch, got {r2}"


def test_endpoints_have_isolated_cache_slots(client, seed_job):
    """Calling one endpoint must not populate another's slot."""
    from fetch_api import jobs as jobs_mod

    seed_job(source_id="greenhouse")
    client.get("/api/sources")

    assert "sources" in jobs_mod._DROPDOWN_CACHE
    assert "locations" not in jobs_mod._DROPDOWN_CACHE
