"""One lazily opened connection pool, plus small query helpers.

The pool is created with open=False and opened on first use, so importing any module works
without a running database. Each new connection sets the search_path to the configured schema
(then public, where the vector extension lives) and registers the pgvector type.
"""

from __future__ import annotations

import atexit
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg
from pgvector.psycopg import register_vector
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings

_pool: ConnectionPool | None = None
_lock = threading.Lock()


def _configure(conn: psycopg.Connection) -> None:
    schema = get_settings().db_schema
    conn.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(schema)))
    register_vector(conn)
    conn.commit()


def get_pool() -> ConnectionPool:
    """The shared pool, created and opened on the first call."""
    global _pool
    with _lock:
        if _pool is None:
            pool = ConnectionPool(
                get_settings().database_url,
                min_size=1,
                max_size=5,
                open=False,
                configure=_configure,
                kwargs={"row_factory": dict_row},
            )
            try:
                pool.open(wait=True, timeout=20)
            except Exception:
                # Right after the app wakes up the first connection can fail. Drop this pool
                # so the next request starts a fresh one instead of reusing a broken one.
                pool.close()
                raise
            _pool = pool
            # Without this the pool's worker threads hold the process for about 20 s at exit.
            atexit.register(close_pool)
        return _pool


def close_pool() -> None:
    """Close the pool; the next call to get_pool() opens a new one (used by tests)."""
    global _pool
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None


@contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    """A pooled connection. The transaction commits on success and rolls back on error."""
    with get_pool().connection() as conn:
        yield conn


Params = Mapping[str, Any] | Sequence[Any] | None


def fetch_all(query: str | sql.Composable, params: Params = None) -> list[dict[str, Any]]:
    """Run one parameterized query and return every row as a dict."""
    with get_conn() as conn:
        return conn.execute(query, params).fetchall()


def fetch_one(query: str | sql.Composable, params: Params = None) -> dict[str, Any] | None:
    """Run one parameterized query and return the first row, or None."""
    with get_conn() as conn:
        return conn.execute(query, params).fetchone()
