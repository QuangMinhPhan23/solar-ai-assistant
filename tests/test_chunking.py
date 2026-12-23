import pytest

from app.retrieval.chunking import chunk_text


def make_text(n_paragraphs: int, length: int) -> str:
    return "\n\n".join(f"p{i} " + "x" * (length - len(f"p{i} ")) for i in range(n_paragraphs))


def test_chunks_never_exceed_size():
    text = make_text(30, 170) + "\n\n" + "y" * 2500
    for chunk in chunk_text(text, size=1000, overlap=150):
        assert len(chunk) <= 1000


def test_overlap_is_characters():
    chunks = chunk_text(make_text(30, 170), size=1000, overlap=150)
    assert len(chunks) > 2
    for previous, current in zip(chunks, chunks[1:], strict=False):
        assert current.startswith(previous[-150:])


def test_long_paragraph_is_cut_and_fully_kept():
    long = "".join(chr(ord("a") + i % 26) for i in range(3000))
    chunks = chunk_text(long, size=1000, overlap=150)
    assert len(chunks) >= 4
    # Removing the overlap prefix and separator restores the original text.
    rebuilt = chunks[0] + "".join(c[150 + 2 :] for c in chunks[1:])
    assert rebuilt == long


def test_every_paragraph_appears():
    text = make_text(12, 300)
    joined = "\n".join(chunk_text(text, size=1000, overlap=150))
    for paragraph in text.split("\n\n"):
        assert paragraph in joined


def test_short_text_is_one_chunk_and_empty_text_none():
    assert chunk_text("hello\n\nworld", size=1000, overlap=150) == ["hello\n\nworld"]
    assert chunk_text("   ", size=1000, overlap=150) == []


@pytest.mark.parametrize("size,overlap", [(100, 100), (100, 150), (100, -1), (0, 0)])
def test_overlap_must_be_smaller_than_size(size, overlap):
    with pytest.raises(ValueError):
        chunk_text("text", size=size, overlap=overlap)
