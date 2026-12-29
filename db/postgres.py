"""Connections to the Supabase Postgres database.

There are two ways in:
- API requests use `fetch_all` and `fetch_one`. They share a few open connections
  and return rows as dicts: row["title"].
- Ingestion and maintenance scripts use `connect`. It opens one connection of
  their own and returns rows as tuples: row[0].
"""
import threading
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from config.settings import settings

# Supabase's public certificate, not a secret. Valid until April 2031. If Supabase
# replaces it, download the new one: Project Settings > Database > SSL Configuration.
SUPABASE_CA = Path(__file__).with_name("supabase-ca.crt")


def _connection_args() -> tuple[str, dict]:
    """Database address and options, the same for both ways in."""
    url = settings.database_url
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    options = {"connect_timeout": 20}
    if ".supabase.co" in url:  # also matches .supabase.com
        # Encrypt, and make sure the server really is Supabase before sending the
        # password. Options win over the address, so it can't ask for less.
        options["sslmode"] = "verify-full"
        if not conninfo_to_dict(url).get("sslrootcert"):
            options["sslrootcert"] = str(SUPABASE_CA)
    return url, options


def connect() -> psycopg.Connection:
    """One connection for scripts and ingestion. Use it as `with connect() as
    conn:`, which commits on success, rolls back on error, and always closes."""
    url, options = _connection_args()
    return psycopg.connect(url, **options)


_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


def get_pool() -> ConnectionPool:
    """Open connections shared by all API requests: opening one takes several
    round trips, so doing it per request would slow every page down.

    The first request creates them. The lock makes requests that arrive at the same
    moment share one pool instead of each making their own.
    """
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = _new_pool()
        return _pool


def _new_pool() -> ConnectionPool:
    """Create the shared connections, without waiting for the first one to open.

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
            # Every statement is saved at once, so API code never calls commit().
            "autocommit": True,
            "row_factory": dict_row,
            # Matching speed depends on the actual skills and location, so let
            # Postgres plan each query for its real values.
            "prepare_threshold": None,
        },
        open=True,
    )


def close_pool() -> None:
    """Close the shared connections when the API stops. Does nothing if no request
    ever opened them."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def fetch_all(sql: str, params=None) -> list[dict]:
    """Run one SQL statement and return all its rows.

    Pass user input in `params`, never inside the SQL text. An insert, update or
    delete must end with `returning ...`, because rows are always read back.
    """
    with get_pool().connection() as conn:
        return conn.execute(sql, params).fetchall()


def fetch_one(sql: str, params=None) -> dict | None:
    """Same as `fetch_all`, but only the first row, or None if there is none."""
    with get_pool().connection() as conn:
        return conn.execute(sql, params).fetchone()
