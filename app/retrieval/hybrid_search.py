"""Hybrid document search, exposed to the agent as the search_documents tool.

The query is embedded locally (app.retrieval.embeddings), then the SQL function hybrid_search
fuses a semantic ranking (cosine distance on pgvector) with a keyword ranking (Postgres full
text, terms ORed) using Reciprocal Rank Fusion with k = 60.
"""

from __future__ import annotations

import sys
from typing import Any

from pydantic import BaseModel, Field

from app.database import fetch_all
from app.retrieval.embeddings import embed_query
from app.tools.common import ToolError, ToolSpec, rnd

SEARCH = """
SELECT chunk_id, chunk_source, chunk_content, rrf_score, semantic_rank, keyword_rank
FROM hybrid_search(%(query_text)s, %(query_embedding)s::vector, %(match_count)s, %(rrf_k)s)
"""


class SearchInput(BaseModel):
    query: str = Field(min_length=2, description="What to look for, in plain words.")
    match_count: int = Field(default=5, ge=1, le=10, description="Number of chunks to return.")


class SearchResult(BaseModel):
    source: str
    content: str
    score: float = Field(description="Reciprocal Rank Fusion score; higher is better.")
    semantic_rank: int | None
    keyword_rank: int | None


class SearchOutput(BaseModel):
    query: str
    results: list[SearchResult]


def search(
    query: str,
    match_count: int = 5,
    rrf_k: int = 60,
    query_embedding: list[float] | None = None,
    embed: Any = embed_query,
) -> list[SearchResult]:
    """Top chunks for the query. Pass query_embedding to skip the embedding call."""
    if query_embedding is None:
        query_embedding = embed(query)
    rows = fetch_all(
        SEARCH,
        {
            "query_text": query,
            "query_embedding": query_embedding,
            "match_count": match_count,
            "rrf_k": rrf_k,
        },
    )
    return [
        SearchResult(
            source=r["chunk_source"],
            content=r["chunk_content"],
            score=rnd(r["rrf_score"], 5),
            semantic_rank=r["semantic_rank"],
            keyword_rank=r["keyword_rank"],
        )
        for r in rows
    ]


def run(params: SearchInput) -> SearchOutput | ToolError:
    results = search(params.query, params.match_count)
    if not results:
        return ToolError(
            error="no_documents",
            message="No document chunks matched.",
            hint="Run: python -m app.retrieval.ingest",
        )
    return SearchOutput(query=params.query, results=results)


TOOL = ToolSpec(
    name="search_documents",
    description=(
        "Search the project documents (system specifications, column meanings, data caveats, "
        "formulas and cleaning decisions). Use for questions about the PV system, the dataset "
        "or how a metric is defined, not for numbers computed from readings."
    ),
    input_model=SearchInput,
    run=run,
)


if __name__ == "__main__":
    for result in search(" ".join(sys.argv[1:]) or "DC capacity"):
        print(f"{result.score:.5f}  {result.source}  {result.content[:100]!r}")
