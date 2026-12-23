"""Shared fixtures.

The `db` fixtures create a throwaway schema in the Docker Postgres, apply db/schema.sql inside
it, point the app at it, and drop it afterwards. They skip, with a reason, when the database is
not reachable.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from app import database
from app.config import get_settings
from app.tools import common

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
MINI_CSV = FIXTURES / "mini_readings.csv"


def _reset_caches() -> None:
    database.close_pool()
    common.get_data_range.cache_clear()


@pytest.fixture(scope="module")
def db_schema():
    """A fresh schema holding the application tables, for the db tests of one module.

    Module scope, so modules that read the real data (tests/test_real_data.py) see public."""
    settings = get_settings()
    try:
        admin = psycopg.connect(settings.database_url, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres not reachable at DATABASE_URL ({exc}); run docker compose up -d")
    name = f"test_{uuid.uuid4().hex[:10]}"
    admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
    admin.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(name)))
    admin.execute((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))

    previous = settings.db_schema
    settings.db_schema = name
    _reset_caches()
    try:
        yield name
    finally:
        _reset_caches()
        settings.db_schema = previous
        admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))
        admin.close()


@pytest.fixture(scope="module")
def mini_loaded(db_schema):
    """The hand-built fixture loaded with the default scope filter."""
    from app.load_data import load_csv

    report = load_csv(MINI_CSV)
    common.get_data_range.cache_clear()
    return report
