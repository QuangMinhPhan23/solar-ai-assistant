"""Loader, pool and hybrid search against the Docker Postgres (throwaway schema)."""

from __future__ import annotations

import pytest

from app import database
from app.database import fetch_all, fetch_one
from app.load_data import load_csv
from app.retrieval.hybrid_search import search
from app.retrieval.ingest import ingest_file
from tests.conftest import MINI_CSV

pytestmark = pytest.mark.db

DIM = 384  # db/schema.sql vector size


def one_hot(*weights: tuple[int, float]) -> list[float]:
    vector = [0.0] * DIM
    for index, weight in weights:
        vector[index] = weight
    return vector


def test_loader_stores_null_never_nan(mini_loaded):
    row = fetch_one(
        "SELECT count(*) FILTER (WHERE active_power IS NULL) AS nulls, "
        "count(*) FILTER (WHERE active_power = 'NaN') AS nans FROM solar_readings"
    )
    assert row == {"nulls": 1, "nans": 0}


def test_loader_all_keeps_out_of_scope_rows(mini_loaded):
    try:
        report = load_csv(MINI_CSV, load_all=True)
        assert report.row_count == 9
    finally:
        load_csv(MINI_CSV)  # restore the default load for the other tests


def test_pool_is_reused(db_schema):
    first = database.get_pool()
    for _ in range(20):
        fetch_all("SELECT 1 AS one")
    assert database.get_pool() is first
    assert first.get_stats()["pool_max"] == 5


def test_hybrid_search_fuses_rankings(db_schema):
    rows = [
        ("about clipping at the inverter limit", one_hot((0, 1.0))),
        ("the DC capacity of the plant is 1,058.4 kWp", one_hot((1, 1.0))),
        ("rainfall and wind readings", one_hot((2, 1.0))),
    ]
    with database.get_conn() as conn:
        conn.execute("DELETE FROM document_chunks")
        for i, (content, vector) in enumerate(rows):
            conn.execute(
                "INSERT INTO document_chunks (source, chunk_index, content, embedding) "
                "VALUES ('fixture', %(i)s, %(content)s, %(vector)s)",
                {"i": i, "content": content, "vector": vector},
            )
    # Semantically closest to chunk 0, then 1, then 2; the keywords match only chunk 1.
    query_vector = one_hot((0, 0.9), (1, 0.3), (2, 0.1))
    results = search("What is the DC capacity?", match_count=3, query_embedding=query_vector)
    assert [r.content[:9] for r in results] == ["the DC ca", "about cli", "rainfall "]
    top = results[0]
    assert (top.semantic_rank, top.keyword_rank) == (2, 1)
    assert top.score == round(1 / (60 + 2) + 1 / (60 + 1), 5)
    assert results[1].keyword_rank is None


def test_ingest_replaces_chunks_of_the_same_source(db_schema, tmp_path):
    doc = tmp_path / "doc.md"
    doc.write_text("\n\n".join(f"paragraph {i} " + "z" * 300 for i in range(8)), encoding="utf-8")

    def fake_embed(texts):
        return [one_hot((i % DIM, 1.0)) for i in range(len(texts))]

    first = ingest_file(doc, "docs/doc.md", embed=fake_embed)
    second = ingest_file(doc, "docs/doc.md", embed=fake_embed)
    count = fetch_one(
        "SELECT count(*) AS n FROM document_chunks WHERE source = %(s)s", {"s": "docs/doc.md"}
    )["n"]
    assert first == second == count
    assert count > 1


def test_process_exits_promptly_after_using_the_pool(db_schema):
    """Regression: an unclosed pool made every CLI command hang about 20 s at exit."""
    import subprocess
    import sys
    import time

    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-c", "from app.database import fetch_one; fetch_one('SELECT 1')"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    elapsed_s = time.monotonic() - started
    assert result.returncode == 0, result.stderr
    assert "couldn't stop thread" not in result.stderr
    assert elapsed_s < 5
