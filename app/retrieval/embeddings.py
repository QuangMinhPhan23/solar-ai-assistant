"""Local text embeddings with fastembed (ONNX runtime, no API key, no network after download).

The model is BAAI/bge-small-en-v1.5 by default: 384 dimensions, about 70 MB, downloaded once
into settings.embedding_cache_dir (relative to the project folder). Documents and queries are
embedded differently: bge adds a search instruction in front of a query, which query_embed
does and passage_embed does not.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import get_settings

EMBEDDING_BATCH_SIZE = 64
PROJECT_DIR = Path(__file__).resolve().parents[2]


@lru_cache(maxsize=1)
def get_embedding_model() -> Any:
    from fastembed import TextEmbedding

    settings = get_settings()
    cache_dir = PROJECT_DIR / settings.embedding_cache_dir  # a relative path is per project
    return TextEmbedding(model_name=settings.embedding_model, cache_dir=str(cache_dir))


def embed_passages(texts: Sequence[str]) -> list[list[float]]:
    """Embeddings for document chunks, in input order."""
    model = get_embedding_model()
    vectors = model.passage_embed(list(texts), batch_size=EMBEDDING_BATCH_SIZE)
    return [vector.tolist() for vector in vectors]


def embed_query(text: str) -> list[float]:
    """Embedding for one search query."""
    model = get_embedding_model()
    return next(iter(model.query_embed(text))).tolist()
