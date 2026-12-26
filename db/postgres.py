"""Connections to the Supabase Postgres database."""
from functools import lru_cache

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from config.settings import settings


def _connection_args() -> tuple[str, dict]:
    url = settings.database_url
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    options = {"connect_timeout": 20}
    if ".supabase.com" in url:
        # Never let the password travel unencrypted if TLS negotiation fails.
        options["sslmode"] = "require"
    return url, options


def connect() -> psycopg.Connection:
    """One connection for scripts and ingestion. Use it as `with connect() as
    conn:`, which commits on success, rolls back on error, and always closes."""
    url, options = _connection_args()
    return psycopg.connect(url, **options)


@lru_cache
def get_pool() -> ConnectionPool:
    """Open connections shared by all API requests: opening one takes several
    round trips, so doing it per request would slow every page down.

    Kept small because Supabase's free session pooler allows about 15 clients in
    total, and ingestion and the dashboard need some of them.
    """
    url, options = _connection_args()
    return ConnectionPool(
        url,
        min_size=1,
        max_size=5,
        timeout=10,
        # Supabase drops idle connections; test one before handing it out.
        check=ConnectionPool.check_connection,
        kwargs={
            **options,
            "autocommit": True,
            "row_factory": dict_row,
            # Matching speed depends on the actual skills and location, so let
            # Postgres plan each query for its real values.
            "prepare_threshold": None,
        },
        open=True,
    )


def close_pool() -> None:
    if get_pool.cache_info().currsize:
        get_pool().close()
        get_pool.cache_clear()


def fetch_all(sql: str, params=None) -> list[dict]:
    with get_pool().connection() as conn:
        return conn.execute(sql, params).fetchall()


def fetch_one(sql: str, params=None) -> dict | None:
    with get_pool().connection() as conn:
        return conn.execute(sql, params).fetchone()
