"""Prepare an empty Postgres database for the assistant: the vector extension and the tables.

Usage (DATABASE_URL from .env or the environment):
    python scripts/setup_db.py
Then load the data with app.load_data and the documents with app.retrieval.ingest.
"""

from __future__ import annotations

import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402


def main() -> int:
    url = get_settings().database_url
    schema_sql = (ROOT / "db" / "schema.sql").read_text(encoding="utf-8")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute(schema_sql)
        tables = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() ORDER BY 1"
        ).fetchall()
    print("ready:", ", ".join(t[0] for t in tables))
    return 0


if __name__ == "__main__":
    sys.exit(main())
