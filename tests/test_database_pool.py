"""The connection pool recovers when the first connection attempt fails (for example while the
database or the network is still waking up)."""

import pytest
from psycopg_pool import PoolTimeout

from app import database


class FlakyPool:
    attempts = 0

    def __init__(self, *args, **kwargs):
        self.closed = False

    def open(self, wait, timeout):
        FlakyPool.attempts += 1
        if FlakyPool.attempts == 1:
            raise PoolTimeout("pool initialization incomplete")

    def close(self):
        self.closed = True


def test_a_failed_first_open_is_retried_on_the_next_call(monkeypatch):
    database.close_pool()
    monkeypatch.setattr(database, "ConnectionPool", FlakyPool)
    FlakyPool.attempts = 0
    with pytest.raises(PoolTimeout):
        database.get_pool()
    pool = database.get_pool()  # a fresh pool, not the broken one
    assert isinstance(pool, FlakyPool) and FlakyPool.attempts == 2
    database._pool = None
