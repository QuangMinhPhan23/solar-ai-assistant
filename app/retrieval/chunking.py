"""Split text into overlapping chunks. Size and overlap are both counted in characters."""

from __future__ import annotations

import re

PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
SEPARATOR = "\n\n"


def chunk_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    """Chunks of at most `size` characters; each chunk after the first starts with the last
    `overlap` characters of the one before it.

    Paragraphs (separated by blank lines) are packed whole into a chunk where they fit. A
    paragraph too long to fit next to the overlap is cut into pieces at fixed character offsets.
    """
    if size <= 0:
        raise ValueError("size must be positive")
    if not 0 <= overlap < size - len(SEPARATOR):
        raise ValueError("overlap must be at least 0 and smaller than size minus 2")

    # Longest piece that still fits after an overlap tail and a separator.
    max_piece = size - overlap - (len(SEPARATOR) if overlap else 0)
    pieces: list[str] = []
    for paragraph in PARAGRAPH_BREAK.split(text.strip()):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= max_piece:
            pieces.append(paragraph)
        else:
            pieces.extend(paragraph[i : i + max_piece] for i in range(0, len(paragraph), max_piece))

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}{SEPARATOR}{piece}" if current else piece
        if len(candidate) <= size:
            current = candidate
            continue
        chunks.append(current)
        tail = current[-overlap:] if overlap else ""
        current = f"{tail}{SEPARATOR}{piece}" if tail else piece
    if current:
        chunks.append(current)
    return chunks
