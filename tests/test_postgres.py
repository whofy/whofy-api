"""Tests for the connection options in db/postgres.py."""
import ssl
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from db import postgres
from db.postgres import _connection_args

_SUPABASE = "postgresql://user:pw@pooler.supabase.com:5432/postgres"


def _options(monkeypatch, url):
    monkeypatch.setattr("config.settings.settings.database_url", url)
    return _connection_args()[1]


@pytest.mark.parametrize("url", [
    _SUPABASE,
    _SUPABASE + "?sslmode=disable",
    _SUPABASE + "?sslmode=require",
    "postgresql://user:pw@db.project.supabase.co:5432/postgres",
])
def test_supabase_is_encrypted_and_its_certificate_is_checked(monkeypatch, url):
    options = _options(monkeypatch, url)
    assert options["sslmode"] == "verify-full"
    assert options["sslrootcert"] == str(postgres.SUPABASE_CA)


def test_certificate_chosen_in_the_address_is_kept(monkeypatch):
    assert "sslrootcert" not in _options(monkeypatch, _SUPABASE + "?sslrootcert=other.crt")


def test_local_database_needs_no_certificate(monkeypatch):
    options = _options(monkeypatch, "postgresql://user:pw@localhost:5432/postgres")
    assert "sslmode" not in options and "sslrootcert" not in options


def test_certificate_file_is_readable():
    ssl.create_default_context(cafile=str(postgres.SUPABASE_CA))


def test_requests_at_the_same_moment_share_one_pool(monkeypatch):
    created = []

    class SlowPool:
        def close(self):
            pass

    def new_pool():
        time.sleep(0.05)  # long enough for the other requests to arrive
        created.append(SlowPool())
        return created[-1]

    monkeypatch.setattr(postgres, "_pool", None)
    monkeypatch.setattr(postgres, "_new_pool", new_pool)
    with ThreadPoolExecutor(8) as threads:
        pools = list(threads.map(lambda _: postgres.get_pool(), range(8)))
    assert len(created) == 1
    assert set(pools) == set(created)

    postgres.close_pool()
    assert postgres._pool is None
