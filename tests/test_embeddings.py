"""The local embedding model: vector size, order, and that search ranks the right text first.

Marked model: the first run downloads about 70 MB into .cache/fastembed.
"""

from __future__ import annotations

import math

import pytest

from app.config import get_settings
from app.retrieval.embeddings import embed_passages, embed_query

pytestmark = pytest.mark.model

PASSAGES = [
    "The DC capacity of the system is 1,058.4 kWp, polycrystalline silicon, fixed tilt.",
    "Global horizontal radiation reads 99999.9 when the sensor fails; treat it as missing.",
    "Kangaroos are marsupials found across Australia.",
]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def test_vector_size_matches_the_schema():
    vectors = embed_passages(PASSAGES)
    assert len(vectors) == len(PASSAGES)
    assert {len(v) for v in vectors} == {get_settings().embedding_dimensions}
    assert len(embed_query("capacity")) == get_settings().embedding_dimensions


def test_order_is_kept_and_queries_find_their_passage():
    vectors = embed_passages(PASSAGES)
    capacity = embed_query("How big is the PV system in kWp?")
    sentinel = embed_query("What does the 99999 irradiance value mean?")
    assert max(range(3), key=lambda i: cosine(capacity, vectors[i])) == 0
    assert max(range(3), key=lambda i: cosine(sentinel, vectors[i])) == 1
