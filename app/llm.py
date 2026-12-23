"""OpenAI client factory and embeddings.

When both Langfuse keys are set, the client comes from langfuse.openai, a drop-in wrapper that
traces every call to the Langfuse server; otherwise it is the plain openai client.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from functools import lru_cache
from typing import Any

from app.config import get_settings

EMBEDDING_BATCH_SIZE = 64


class MissingAPIKeyError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def get_openai_client() -> Any:
    settings = get_settings()
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        raise MissingAPIKeyError("OPENAI_API_KEY is not set (put it in .env or the environment).")
    api_key = settings.openai_api_key.get_secret_value()
    if settings.tracing_enabled:
        os.environ.setdefault("LANGFUSE_PUBLIC_KEY", settings.langfuse_public_key or "")
        os.environ.setdefault(
            "LANGFUSE_SECRET_KEY", settings.langfuse_secret_key.get_secret_value()
        )
        os.environ.setdefault("LANGFUSE_HOST", settings.langfuse_host)
        from langfuse.openai import OpenAI as TracedOpenAI

        return TracedOpenAI(api_key=api_key)
    from openai import OpenAI

    return OpenAI(api_key=api_key)


def embed_texts(texts: Sequence[str], client: Any = None) -> list[list[float]]:
    """Embeddings for texts, in order, requested in batches of EMBEDDING_BATCH_SIZE."""
    settings = get_settings()
    client = client or get_openai_client()
    vectors: list[list[float]] = []
    for i in range(0, len(texts), EMBEDDING_BATCH_SIZE):
        batch = list(texts[i : i + EMBEDDING_BATCH_SIZE])
        response = client.embeddings.create(
            model=settings.embedding_model,
            input=batch,
            dimensions=settings.embedding_dimensions,
        )
        vectors.extend(item.embedding for item in sorted(response.data, key=lambda d: d.index))
    return vectors
