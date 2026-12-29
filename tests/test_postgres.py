"""Tests for the connection options in db/postgres.py."""
import pytest

from db.postgres import _connection_args

_SUPABASE = "postgresql://user:pw@pooler.supabase.com:5432/postgres"


@pytest.mark.parametrize("url, sslmode", [
    (_SUPABASE, "require"),
    (_SUPABASE + "?sslmode=disable", "require"),
    (_SUPABASE + "?sslmode=prefer", "require"),
    (_SUPABASE + "?sslmode=verify-full", None),
    (_SUPABASE + "?sslmode=verify-ca", None),
    ("postgresql://user:pw@localhost:5432/postgres", None),
])
def test_supabase_is_always_encrypted_and_a_stricter_choice_is_kept(monkeypatch, url, sslmode):
    """None means: we pass no option, so the choice in the address counts."""
    monkeypatch.setattr("config.settings.settings.database_url", url)
    assert _connection_args()[1].get("sslmode") == sslmode
