"""Embed docs/*.md into document_chunks.

    python -m app.retrieval.ingest [--docs docs]

Each file is chunked (1,000 characters, 150 characters overlap), embedded locally in batches
and inserted. Re-running replaces the chunks of the same source file.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.database import fetch_one, get_conn
from app.retrieval.chunking import chunk_text
from app.retrieval.embeddings import embed_passages

CHUNK_SIZE_CHARS = 1000
CHUNK_OVERLAP_CHARS = 150

EMBEDDING_COLUMN_TYPE = """
SELECT format_type(a.atttypid, a.atttypmod) AS column_type
FROM pg_attribute a
WHERE a.attrelid = 'document_chunks'::regclass AND a.attname = 'embedding'
"""


class EmbeddingSizeMismatchError(RuntimeError):
    pass


def check_embedding_column() -> None:
    """Raise if document_chunks.embedding is not vector(settings.embedding_dimensions).

    db/schema.sql runs only on an empty Docker volume, so a database created before the vector
    size changed keeps the old column type.
    """
    expected = f"vector({get_settings().embedding_dimensions})"
    row = fetch_one(EMBEDDING_COLUMN_TYPE)
    actual = row["column_type"] if row else None
    if actual != expected:
        raise EmbeddingSizeMismatchError(
            f"document_chunks.embedding is {actual}, the embedding model gives {expected}. "
            "Recreate the table: DROP TABLE document_chunks; DROP FUNCTION hybrid_search; "
            "then apply db/schema.sql again."
        )


def ingest_file(path: Path, source: str, embed: Any = embed_passages) -> int:
    """Replace the chunks of one source; returns the number of chunks written."""
    chunks = chunk_text(path.read_text(encoding="utf-8"), CHUNK_SIZE_CHARS, CHUNK_OVERLAP_CHARS)
    vectors = embed(chunks) if chunks else []
    with get_conn() as conn:
        conn.execute("DELETE FROM document_chunks WHERE source = %(source)s", {"source": source})
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO document_chunks (source, chunk_index, content, embedding) "
                "VALUES (%(source)s, %(chunk_index)s, %(content)s, %(embedding)s)",
                [
                    {
                        "source": source,
                        "chunk_index": i,
                        "content": chunk,
                        "embedding": vector,
                    }
                    for i, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
                ],
            )
    return len(chunks)


def ingest_dir(docs_dir: Path, embed: Any = embed_passages) -> dict[str, int]:
    """Ingest every .md file under docs_dir; returns chunks written per source."""
    written = {}
    for path in sorted(docs_dir.glob("*.md")):
        source = path.as_posix()
        written[source] = ingest_file(path, source, embed)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Embed docs/*.md into document_chunks")
    parser.add_argument("--docs", type=Path, default=Path("docs"))
    args = parser.parse_args(argv)
    check_embedding_column()
    written = ingest_dir(args.docs)
    for source, n in written.items():
        print(f"{source}: {n} chunks")
    print(f"total: {sum(written.values())} chunks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
