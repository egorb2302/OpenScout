import hashlib
import time

import pytest

from scout.chunking import (
    ChunkDraft,
    ChunkingError,
    chunk_text,
    validate_chunk_config,
    validate_chunk_slice,
)
from scout.embedding import LocalHashEmbeddingModel


def _dm(text: str, heading: str | None = None, **kwargs) -> list[ChunkDraft]:
    return chunk_text(
        text,
        {"schema": "scout-page-map-v1", "page_count": 0, "pages": []},
        parser_rev="plain-v1",
        **kwargs,
    )


def test_chunking_headings_paragraphs_offsets_and_pages() -> None:
    text = "# Требования\n\nPython and SQL experience.\n\n\n# О проекте\n\nRAG evaluation."
    page_map = {
        "schema": "scout-page-map-v1",
        "page_count": 2,
        "pages": [
            {"page": 1, "char_start": 0, "char_end": text.index("# О проекте")},
            {"page": 2, "char_start": text.index("# О проекте"), "char_end": len(text)},
        ],
    }
    chunks = chunk_text(text, page_map, parser_rev="txt-v1", max_tokens=250, overlap_tokens=0)
    assert len(chunks) == 2
    assert chunks[0].heading == "Требования"
    assert chunks[0].page == 1
    assert chunks[1].heading == "О проекте"
    assert chunks[1].page == 2
    for index, chunk in enumerate(chunks):
        assert chunk.position == index
        assert chunk.normalized_text == text[chunk.char_start : chunk.char_end]
        assert chunk.content_hash == hashlib.sha256(chunk.normalized_text.encode()).hexdigest()
    validate_chunk_slice(
        text,
        chunks,
        max_tokens=250,
        overlap_tokens=0,
        parser_rev="txt-v1",
        page_map=page_map,
    )


def test_chunk_window_progress_overlap_and_zero_overlap() -> None:
    paragraphs = ["word " * 225, "other " * 225]
    text = "\n\n".join(paragraphs).strip()
    chunks = chunk_text(
        text,
        None,
        parser_rev="plain-v1",
        max_tokens=250,
        overlap_tokens=0,
    )
    assert len(chunks) >= 2
    ends = [chunk.char_end for chunk in chunks]
    assert ends == sorted(ends) and len(set(ends)) == len(ends)
    assert chunks[-1].char_end == len(text)
    assert all(chunk.token_count <= 250 for chunk in chunks)
    validate_chunk_slice(text, chunks, max_tokens=250, overlap_tokens=0, parser_rev="plain-v1")
    overlapped = chunk_text(
        text,
        None,
        parser_rev="plain-v1",
        max_tokens=250,
        overlap_tokens=60,
    )
    assert len(overlapped) >= 2
    assert len({chunk.char_end for chunk in overlapped}) == len(overlapped)
    validate_chunk_slice(text, overlapped, max_tokens=250, overlap_tokens=60, parser_rev="plain-v1")


def test_chunk_duplicate_end_regression_and_short_paragraph_preservation() -> None:
    first = " ".join(f"a{i}" for i in range(450))
    second = " ".join(f"b{i}" for i in range(450))
    text = first + "\n\n" + second
    chunks = chunk_text(
        text,
        None,
        parser_rev="plain-v1",
        max_tokens=450,
        overlap_tokens=60,
    )
    assert len({chunk.char_end for chunk in chunks}) == len(chunks)
    assert chunks[0].token_count == 450
    assert chunks[0].normalized_text == first
    assert any(chunk.normalized_text == second for chunk in chunks)
    validate_chunk_slice(text, chunks, max_tokens=450, overlap_tokens=60, parser_rev="plain-v1")


def test_chunk_token_limits_250_450_800_and_single_token_first_paragraph() -> None:
    text = "x\n\n" + " ".join(f"w{i}" for i in range(1200))
    for limit in (250, 450, 800):
        chunks = _dm(text, max_tokens=limit, overlap_tokens=60)
        assert chunks[0].normalized_text == "x"
        assert all(chunk.token_count <= limit for chunk in chunks)
        assert all(chunk.char_end > chunk.char_start for chunk in chunks)
        validate_chunk_slice(
            text,
            chunks,
            max_tokens=limit,
            overlap_tokens=60,
            parser_rev="plain-v1",
        )


def test_chunk_page_boundary_context_with_zero_overlap() -> None:
    page_one = " ".join(f"p{i}" for i in range(300))
    page_two = " ".join(f"q{i}" for i in range(300))
    text = page_one + "\n\n" + page_two
    split = len(page_one) + 2
    page_map = {
        "schema": "scout-page-map-v1",
        "page_count": 2,
        "pages": [
            {"page": 1, "char_start": 0, "char_end": split},
            {"page": 2, "char_start": split, "char_end": len(text)},
        ],
    }
    chunks = chunk_text(
        text,
        page_map,
        parser_rev="pdf-v1",
        max_tokens=250,
        overlap_tokens=0,
    )
    boundary_chunk = next(chunk for chunk in chunks if chunk.char_start < split <= chunk.char_end)
    assert boundary_chunk.page == 1
    assert "q0" in boundary_chunk.normalized_text or any(
        "p299" in chunk.normalized_text and "q0" in chunk.normalized_text for chunk in chunks
    )
    assert chunks[-1].char_end == len(text)
    validate_chunk_slice(
        text,
        chunks,
        max_tokens=250,
        overlap_tokens=0,
        parser_rev="pdf-v1",
        page_map=page_map,
    )


def test_chunk_limits_and_validation_errors() -> None:
    punctuation = "!" * 300000
    with pytest.raises(ChunkingError) as limit_exc:
        chunk_text(
            punctuation,
            None,
            parser_rev="plain-v1",
            max_tokens=250,
            overlap_tokens=60,
            dimension=2048,
        )
    assert limit_exc.value.code == "index_limit_exceeded"
    for bad in ((50, 10), (250, 61), (250, 250), (801, 60)):
        with pytest.raises(ChunkingError):
            validate_chunk_config(*bad)
    valid = _dm("hello world", max_tokens=250, overlap_tokens=60)
    tampered = [
        ChunkDraft(
            position=valid[0].position,
            heading=valid[0].heading,
            page=valid[0].page,
            char_start=valid[0].char_start,
            char_end=valid[0].char_end,
            token_count=valid[0].token_count,
            normalized_text="wrong",
            content_hash=valid[0].content_hash,
            parser_rev=valid[0].parser_rev,
        )
    ]
    with pytest.raises(ValueError):
        validate_chunk_slice(
            "hello world",
            tampered,
            max_tokens=250,
            overlap_tokens=60,
            parser_rev="plain-v1",
        )


def test_embedding_model_ru_en_determinism_dimension_and_fallback() -> None:
    model = LocalHashEmbeddingModel(dimension=16)
    ru_a = model.embed_one("Опыт оценки RAG и поиска по документам")
    ru_b = model.embed_one("Оценка RAG и поиск по документам")
    ru_c = model.embed_one("Повар и водитель грузовика")
    en_a = model.embed_one("Experience evaluating RAG retrieval quality")
    en_b = model.embed_one("RAG retrieval quality evaluation")
    en_c = model.embed_one("Truck driver and chef")
    assert len(ru_a) == 16
    assert ru_a == model.embed_one("Опыт оценки RAG и поиска по документам")
    assert abs(sum(value * value for value in ru_a) ** 0.5 - 1.0) < 1e-9

    def cosine(left: list[float], right: list[float]) -> float:
        return sum(a * b for a, b in zip(left, right, strict=True))

    assert cosine(ru_a, ru_b) > cosine(ru_a, ru_c)
    assert cosine(en_a, en_b) > cosine(en_a, en_c)
    assert model.embed_one("   ") == [0.0] * 16
    punct = model.embed_one("!!! ???")
    assert any(value != 0.0 for value in punct)
    assert len(LocalHashEmbeddingModel(dimension=384).embed_one("text")) == 384
    with pytest.raises(ValueError):
        LocalHashEmbeddingModel(dimension=7)
    collision_model = LocalHashEmbeddingModel(dimension=8)
    for index in range(10000):
        candidate = f"token{index}"
        digest = hashlib.sha256(f"w:{candidate}".encode()).digest()
        bucket = int.from_bytes(digest[:8], "big") % 8
        sign = 1 if digest[8] & 1 == 0 else -1
        if candidate == "token0":
            first_bucket, first_sign = bucket, sign
        elif bucket == first_bucket and sign != first_sign:
            vector = collision_model.embed_one("token0 " + candidate)
            assert any(value != 0.0 for value in vector)
            break
    else:
        pytest.fail("no collision pair found")


def test_chunk_text_short_paragraphs_300k_chars_is_linear() -> None:
    text = "a\n\n" * 99_999
    started = time.perf_counter()
    chunks = chunk_text(
        text,
        None,
        parser_rev="plain-v1",
        max_tokens=800,
        overlap_tokens=0,
    )
    elapsed = time.perf_counter() - started
    assert len(chunks) == 125
    assert all(chunk.token_count <= 800 for chunk in chunks)
    assert sum(chunk.token_count for chunk in chunks) == 99_999
    assert chunks[-1].normalized_text.endswith("a")
    assert elapsed < 5.0


def test_chunk_text_heading_metadata_total_cap() -> None:
    long_heading = "h" * 160_000
    text = f"# {long_heading}\n\n" + "a\n\n" * 300
    assert len(text) < 300_000
    with pytest.raises(ChunkingError) as exc:
        chunk_text(
            text,
            None,
            parser_rev="md-v1",
            max_tokens=250,
            overlap_tokens=0,
        )
    assert exc.value.code == "index_limit_exceeded"


def test_chunk_text_long_heading_spaces_is_linear() -> None:
    heading = "a" + " " * 290_000 + "b"
    text = f"# {heading}\n\nBody."
    assert len(text) < 300_000
    started = time.perf_counter()
    chunks = chunk_text(
        text,
        None,
        parser_rev="md-v1",
        max_tokens=250,
        overlap_tokens=0,
    )
    elapsed = time.perf_counter() - started
    assert len(chunks) == 1
    assert chunks[0].heading == heading
    assert elapsed < 5.0


def test_validate_chunk_slice_rejects_heading_and_section_merge() -> None:
    text = "# One\n\nAlpha.\n\n# Two\n\nBeta."
    chunks = chunk_text(text, None, parser_rev="md-v1", max_tokens=250, overlap_tokens=0)
    assert [chunk.heading for chunk in chunks] == ["One", "Two"]
    validate_chunk_slice(
        text,
        chunks,
        max_tokens=250,
        overlap_tokens=0,
        parser_rev="md-v1",
    )
    first = chunks[0]
    wrong_heading = ChunkDraft(
        position=first.position,
        heading="Wrong",
        page=first.page,
        char_start=first.char_start,
        char_end=first.char_end,
        token_count=first.token_count,
        normalized_text=first.normalized_text,
        content_hash=first.content_hash,
        parser_rev=first.parser_rev,
    )
    with pytest.raises(ValueError, match="heading"):
        validate_chunk_slice(
            text,
            [wrong_heading, chunks[1]],
            max_tokens=250,
            overlap_tokens=0,
            parser_rev="md-v1",
        )
    merged_text = text[chunks[0].char_start : chunks[-1].char_end]
    merged = ChunkDraft(
        position=0,
        heading=chunks[0].heading,
        page=chunks[0].page,
        char_start=chunks[0].char_start,
        char_end=chunks[-1].char_end,
        token_count=sum(chunk.token_count for chunk in chunks),
        normalized_text=merged_text,
        content_hash=hashlib.sha256(merged_text.encode("utf-8")).hexdigest(),
        parser_rev="md-v1",
    )
    with pytest.raises(ValueError, match="sections"):
        validate_chunk_slice(
            text,
            [merged],
            max_tokens=250,
            overlap_tokens=0,
            parser_rev="md-v1",
        )
