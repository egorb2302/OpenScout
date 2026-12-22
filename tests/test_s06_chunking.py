from scout.chunking import chunk_text, validate_chunk_slice
from scout.lexical import analyze_text, build_chunk_lexical_metadata, lexical_document_text_v1


def _validate(
    text: str,
    chunks,
    *,
    max_tokens: int,
    overlap: int,
    page_map=None,
    parser_rev: str = "txt-v1",
) -> None:
    validate_chunk_slice(
        text,
        chunks,
        max_tokens=max_tokens,
        overlap_tokens=overlap,
        parser_rev=parser_rev,
        page_map=page_map,
    )


def _assert_protected_intervals_whole(text: str, chunks) -> None:
    spans, _ = analyze_text(text)
    protected = [
        span
        for span in spans
        if span.kind in {"tech", "generic"}
        and len(text[span.start : span.end].encode("utf-8")) <= 200
    ]
    assert protected
    for span in protected:
        assert any(
            chunk.char_start <= span.start and span.end <= chunk.char_end for chunk in chunks
        )
        for chunk in chunks:
            assert not (span.start < chunk.char_start < span.end)
            assert not (span.start < chunk.char_end < span.end)


def test_chunk_v2_keeps_protected_token_at_overlap_boundary() -> None:
    text = " ".join(["x"] * 389 + ["C#"] + ["y"] * 200)
    chunks = chunk_text(text, None, parser_rev="txt-v1", max_tokens=450, overlap_tokens=60)
    _validate(text, chunks, max_tokens=450, overlap=60)
    _assert_protected_intervals_whole(text, chunks)
    assert any("C#" in chunk.normalized_text for chunk in chunks)
    assert len(chunks) >= 2


def test_chunk_v2_850_token_default_overlap_keeps_csharp() -> None:
    text = " ".join(["x"] * 449 + ["C#"] + ["y"] * 400)
    chunks = chunk_text(text, None, parser_rev="txt-v1", max_tokens=450, overlap_tokens=60)
    _validate(text, chunks, max_tokens=450, overlap=60)
    _assert_protected_intervals_whole(text, chunks)
    assert any("C#" in chunk.normalized_text for chunk in chunks)
    assert all(not chunk.normalized_text.endswith("C") for chunk in chunks)


def test_chunk_v2_retry_without_overlap_for_eligible_long_span() -> None:
    span = "a-" * 95 + "a"
    text = " ".join(["x"] * 250) + " " + span
    chunks = chunk_text(text, None, parser_rev="txt-v1", max_tokens=250, overlap_tokens=60)
    _validate(text, chunks, max_tokens=250, overlap=60)
    assert any(span in chunk.normalized_text for chunk in chunks)
    assert len(chunks) == 2
    assert chunks[1].token_count == 191


def test_chunk_v2_oversized_span_and_chain_fallback_validate() -> None:
    oversized = "a-" * 250 + "a"
    text = " ".join(["x"] * 10) + " " + oversized
    chunks = chunk_text(text, None, parser_rev="txt-v1", max_tokens=250, overlap_tokens=60)
    _validate(text, chunks, max_tokens=250, overlap=60)
    assert chunks[-1].char_end == len(text)
    assert all(chunk.token_count <= 250 for chunk in chunks)
    chain = "²".join(["Node.js"] * 125)
    chain_chunks = chunk_text(chain, None, parser_rev="txt-v1", max_tokens=250, overlap_tokens=60)
    _validate(chain, chain_chunks, max_tokens=250, overlap=60)
    assert all(chunk.token_count <= 250 for chunk in chain_chunks)
    assert chain_chunks[-1].char_end == len(chain)
    assert lexical_document_text_v1(None, oversized) == ""


def test_chunk_v2_page_boundary_protected_token_zero_and_default_overlap() -> None:
    first = " ".join(["p"] * 246) + " C#"
    second = " ".join(["q"] * 250)
    text = first + "\n\n" + second
    split = len(first) + 2
    page_map = {
        "schema": "scout-page-map-v1",
        "page_count": 2,
        "pages": [
            {"page": 1, "char_start": 0, "char_end": split},
            {"page": 2, "char_start": split, "char_end": len(text)},
        ],
    }
    for overlap in (0, 60):
        chunks = chunk_text(
            text,
            page_map,
            parser_rev="pdf-v1",
            max_tokens=250,
            overlap_tokens=overlap,
        )
        _validate(
            text,
            chunks,
            max_tokens=250,
            overlap=overlap,
            page_map=page_map,
            parser_rev="pdf-v1",
        )
        _assert_protected_intervals_whole(text, chunks)
        assert any("C#" in chunk.normalized_text for chunk in chunks)
        assert all(not chunk.normalized_text.endswith("C") for chunk in chunks)


def test_chunk_v2_reference_and_lexical_spans_protected() -> None:
    text = "Experience with .NET and ASP.NET. Node.js developer role."
    spans, oversized = analyze_text(text)
    assert oversized == 0
    assert any(span.display == ".net" and span.primary == ("tdotnet",) for span in spans)
    assert any(span.display == "asp.net" for span in spans)
    assert any(span.display == "node.js" for span in spans)
    assert "tdotnet" in lexical_document_text_v1(None, text)
    assert "taspdotnet" in lexical_document_text_v1(None, text)
    assert "wdeveloper" in lexical_document_text_v1(None, text)


def test_chunk_v2_protected_names_never_split_across_overlaps() -> None:
    tokens = ["C++", "C#", ".NET", "ASP.NET", "Node.js", "C#-developer", ".NET-based"]
    for token in tokens:
        for overlap in (0, 60):
            text = " ".join(["x"] * 449 + [token] + ["y"] * 450)
            chunks = chunk_text(
                text,
                None,
                parser_rev="txt-v1",
                max_tokens=450,
                overlap_tokens=overlap,
            )
            _validate(text, chunks, max_tokens=450, overlap=overlap)
            _assert_protected_intervals_whole(text, chunks)
            assert any(token in chunk.normalized_text for chunk in chunks), (token, overlap)
            for chunk in chunks:
                if token in {"C++", "C#", "F#"}:
                    assert not chunk.normalized_text.endswith(("C+", "C", "F"))


def test_large_document_binary_span_selection() -> None:
    text = "a " * 149999 + "a"
    chunks = chunk_text(text, None, parser_rev="txt-v1", max_tokens=450, overlap_tokens=60)
    _validate(text, chunks, max_tokens=450, overlap=60)
    metadata = build_chunk_lexical_metadata(text, chunks)
    assert len(chunks) > 300
    assert len(metadata) == len(chunks)
    assert all(entry[0] for entry in metadata)


def test_chunk_v2_many_protected_clusters_fast_lookup() -> None:
    text = ("C# " * 99999) + "C#"
    chunks = chunk_text(text, None, parser_rev="txt-v1", max_tokens=450, overlap_tokens=60)
    _validate(text, chunks, max_tokens=450, overlap=60)
    assert len(chunks) > 400
