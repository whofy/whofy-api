"""
Tests for the saved-jobs endpoints in fetch_api/saved_jobs.py.

Guards:
  - malformed IDs give 400, not 500
  - saving the same job twice keeps one row
  - the list is an envelope: {jobs, total, skip, limit}
  - a job that expired stays in the list, marked expired, and can be removed
  - one user never sees or removes another user's saves
"""
from uuid import uuid4

import pytest

OTHER_USER = "22222222-2222-2222-2222-222222222222"


@pytest.fixture(autouse=True)
def _account(add_user):
    add_user()


@pytest.fixture
def save(client, auth_headers):
    return lambda job_id: client.post("/api/saved-jobs", json={"job_id": job_id}, headers=auth_headers)


def _count(pg):
    return pg.execute("select count(*) as n from public.saved_jobs").fetchone()["n"]


def test_saving_twice_keeps_one_row(pg, save, seed_job):
    job_id = seed_job()
    assert save(job_id).json() == {"status": "saved"}
    assert save(job_id).json() == {"status": "already_saved"}
    assert _count(pg) == 1


def test_save_bad_or_unknown_job(save):
    bad = save("not-a-valid-id")
    assert (bad.status_code, bad.json()["detail"]) == (400, "Invalid job ID")
    assert save("66f0c0ffee0123456789abcd").status_code == 400  # an old MongoDB id
    assert save(str(uuid4())).status_code == 404


def test_save_after_the_account_was_deleted(pg, save, seed_job):
    job_id = seed_job()
    pg.execute("delete from auth.users")
    assert save(job_id).status_code == 401


def test_unsave(client, pg, save, seed_job, auth_headers):
    job_id = seed_job()
    save(job_id)
    r = client.delete(f"/api/saved-jobs/{job_id}", headers=auth_headers)
    assert (r.status_code, r.json()) == (200, {"status": "removed"})
    assert _count(pg) == 0
    assert client.delete(f"/api/saved-jobs/{job_id}", headers=auth_headers).status_code == 404
    assert client.delete("/api/saved-jobs/not-a-valid-id", headers=auth_headers).status_code == 400


def test_empty_list_shape(client, auth_headers):
    r = client.get("/api/saved-jobs", headers=auth_headers)
    assert r.json() == {"jobs": [], "total": 0, "skip": 0, "limit": 50}


def test_list_is_newest_first_and_paged(client, save, seed_job, auth_headers):
    ids = [seed_job() for _ in range(5)]
    for job_id in ids:
        save(job_id)
    body = client.get("/api/saved-jobs?skip=1&limit=2", headers=auth_headers).json()
    assert (body["total"], body["skip"], body["limit"]) == (5, 1, 2)
    assert [j["id"] for j in body["jobs"]] == [ids[3], ids[2]]
    assert set(client.get("/api/saved-jobs/ids", headers=auth_headers).json()) == set(ids)


def test_expired_job_stays_listed_and_can_be_removed(client, pg, save, seed_job, auth_headers):
    live, old = seed_job(title="Live"), seed_job(title="Old")
    save(live)
    save(old)
    pg.execute("update public.jobs set expired_at = now() where id = %s", (old,))
    jobs = client.get("/api/saved-jobs", headers=auth_headers).json()["jobs"]
    assert {j["title"]: j["expired"] for j in jobs} == {"Live": False, "Old": True}
    assert client.delete(f"/api/saved-jobs/{old}", headers=auth_headers).status_code == 200


def test_users_cannot_touch_each_others_saves(client, pg, add_user, seed_job, auth_headers):
    job_id = seed_job()
    add_user(OTHER_USER, "other@example.com")
    pg.execute("insert into public.saved_jobs (user_id, job_id) values (%s, %s)", (OTHER_USER, job_id))
    assert client.get("/api/saved-jobs", headers=auth_headers).json()["total"] == 0
    assert client.get("/api/saved-jobs/ids", headers=auth_headers).json() == []
    assert client.delete(f"/api/saved-jobs/{job_id}", headers=auth_headers).status_code == 404
    assert _count(pg) == 1


def test_saved_jobs_requires_auth(unauth_client):
    assert unauth_client.get("/api/saved-jobs").status_code == 401


# ── Account deletion ─────────────────────────────────────────────────────────

def _fake_supabase(monkeypatch, status, on_delete=lambda: None):
    import httpx
    from config.settings import settings

    monkeypatch.setattr(settings, "supabase_url", "https://project.test")
    monkeypatch.setattr(settings, "supabase_service_role_key", "key")

    def _delete(url, **kwargs):
        on_delete()
        return httpx.Response(status)
    monkeypatch.setattr("fetch_api.account.httpx.delete", _delete)


def test_deleting_the_account_removes_saved_jobs(client, pg, save, seed_job, auth_headers, monkeypatch):
    save(seed_job())
    _fake_supabase(monkeypatch, 200, lambda: pg.execute("delete from auth.users"))
    assert client.delete("/api/account", headers=auth_headers).json() == {"status": "deleted"}
    assert _count(pg) == 0
    assert pg.execute("select * from public.users").fetchall() == []


def test_failed_account_deletion_keeps_saved_jobs(client, pg, save, seed_job, auth_headers, monkeypatch):
    save(seed_job())
    _fake_supabase(monkeypatch, 500)
    assert client.delete("/api/account", headers=auth_headers).status_code == 502
    assert _count(pg) == 1
