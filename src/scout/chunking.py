import hashlib
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Any

from scout.lexical import MAX_LEXICAL_SPAN_BYTES, analyze_text
from scout.limits import (
    DEFAULT_CHUNK_MAX_TOKENS,
    DEFAULT_CHUNK_OVERLAP_TOKENS,
    MAX_CHUNK_HEADING_TOTAL_CHARS,
    MAX_CHUNK_MAX_TOKENS,
    MAX_CHUNK_OVERLAP_TOKENS,
    MAX_CHUNKS_PER_GENERATION,
    MAX_EMBEDDING_VALUES_PER_GENERATION,
    MIN_CHUNK_MAX_TOKENS,
)

CHUNKER_REVISION = "paragraph-heading-v2"
LEGACY_CHUNKER_REVISION = "paragraph-heading-v1"
SUPPORTED_CHUNKER_REVISIONS = (CHUNKER_REVISION, LEGACY_CHUNKER_REVISION)
TOKENIZER_ID = "scout-token-v1"
CHUNK_NORMALIZATION_ID = "scout-normalize-v1"
DEFAULT_MAX_TOKENS = DEFAULT_CHUNK_MAX_TOKENS
DEFAULT_OVERLAP_TOKENS = DEFAULT_CHUNK_OVERLAP_TOKENS
MIN_MAX_TOKENS = MIN_CHUNK_MAX_TOKENS
MAX_MAX_TOKENS = MAX_CHUNK_MAX_TOKENS
MAX_OVERLAP_TOKENS = MAX_CHUNK_OVERLAP_TOKENS
HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+)$", re.MULTILINE)
TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)
BLANK_LINE_RE = re.compile(r"\n[ \t]*\n+")


class ChunkingError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class TokenSpan:
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    position: int
    heading: str | None
    page: int | None
    char_start: int
    char_end: int
    token_count: int
    normalized_text: str
    content_hash: str
    parser_rev: str


@dataclass(frozen=True, slots=True)
class Section:
    start: int
    end: int
    heading: str | None


def validate_chunk_config(max_tokens: int, overlap_tokens: int) -> None:
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int):
        raise ChunkingError("invalid_chunk_config")
    if isinstance(overlap_tokens, bool) or not isinstance(overlap_tokens, int):
        raise ChunkingError("invalid_chunk_config")
    if not MIN_MAX_TOKENS <= max_tokens <= MAX_MAX_TOKENS:
        raise ChunkingError("invalid_chunk_config")
    if not 0 <= overlap_tokens <= MAX_OVERLAP_TOKENS or overlap_tokens >= max_tokens:
        raise ChunkingError("invalid_chunk_config")


def _sections(text: str) -> list[Section]:
    matches = list(HEADING_RE.finditer(text))
    if not matches:
        return [Section(0, len(text), None)] if text else []
    sections: list[Section] = []
    if matches[0].start() > 0:
        sections.append(Section(0, matches[0].start(), None))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections.append(Section(match.start(), end, match.group(2).strip()))
    return sections


def _tokens(text: str, section_start: int, section_end: int) -> list[TokenSpan]:
    spans: list[TokenSpan] = []
    segment = text[section_start:section_end]
    for match in TOKEN_RE.finditer(segment):
        spans.append(TokenSpan(section_start + match.start(), section_start + match.end()))
    return spans


def _page_ranges(page_map: Any) -> list[tuple[int, int, int]]:
    if not isinstance(page_map, dict):
        return []
    pages = page_map.get("pages")
    if not isinstance(pages, list):
        return []
    ranges: list[tuple[int, int, int]] = []
    for entry in pages:
        if not isinstance(entry, dict):
            continue
        page = entry.get("page")
        start = entry.get("char_start")
        end = entry.get("char_end")
        if (
            isinstance(page, int)
            and not isinstance(page, bool)
            and isinstance(start, int)
            and not isinstance(start, bool)
            and isinstance(end, int)
            and not isinstance(end, bool)
            and end > start
        ):
            ranges.append((start, end, page))
    return sorted(ranges)


def _page_for_offset(ranges: list[tuple[int, int, int]], offset: int) -> int | None:
    for start, end, page in ranges:
        if start <= offset < end:
            return page
    return None


def _paragraph_boundaries(
    text: str,
    section: Section,
    tokens: list[TokenSpan],
    page_starts: set[int],
) -> list[int]:
    boundaries: set[int] = set()
    segment = text[section.start : section.end]
    token_starts = [token.start for token in tokens]
    for match in BLANK_LINE_RE.finditer(segment):
        separator_end = section.start + match.end()
        if separator_end in page_starts:
            continue
        first_after = bisect_left(token_starts, separator_end)
        if 0 < first_after < len(tokens):
            boundaries.add(first_after)
    return sorted(boundaries)


def _page_boundary_tokens(
    tokens: list[TokenSpan],
    ranges: list[tuple[int, int, int]],
) -> set[int]:
    if not ranges:
        return set()
    result: set[int] = set()
    previous_page = _page_for_offset(ranges, tokens[0].start) if tokens else None
    for index in range(1, len(tokens)):
        current_page = _page_for_offset(ranges, tokens[index].start)
        if previous_page is not None and current_page is not None and current_page != previous_page:
            result.add(index)
        if current_page is not None:
            previous_page = current_page
    return result


def _protected_clusters(
    text: str,
    section_start: int,
    section_end: int,
    tokens: list[TokenSpan],
    max_tokens: int,
) -> list[tuple[int, int]]:
    if not tokens:
        return []
    spans, _ = analyze_text(text[section_start:section_end])
    if not spans:
        return []
    starts = [token.start for token in tokens]
    ends = [token.end for token in tokens]
    ranges: list[tuple[int, int, int, int]] = []
    for span in spans:
        if span.kind not in {"tech", "generic"}:
            continue
        absolute_start = section_start + span.start
        absolute_end = section_start + span.end
        token_start = bisect_right(ends, absolute_start)
        token_end = bisect_left(starts, absolute_end)
        if token_end <= token_start:
            continue
        ranges.append((token_start, token_end, absolute_start, absolute_end))
    if not ranges:
        return []
    ranges.sort(key=lambda item: (item[0], item[1]))
    merged: list[list[int]] = []
    for token_start, token_end, char_start, char_end in ranges:
        if merged and token_start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], token_end)
            merged[-1][2] = min(merged[-1][2], char_start)
            merged[-1][3] = max(merged[-1][3], char_end)
        else:
            merged.append([token_start, token_end, char_start, char_end])
    clusters: list[tuple[int, int]] = []
    for token_start, token_end, char_start, char_end in merged:
        if token_end - token_start > max_tokens:
            continue
        if len(text[char_start:char_end].encode("utf-8")) > MAX_LEXICAL_SPAN_BYTES:
            continue
        clusters.append((token_start, token_end))
    return clusters


def _containing_cluster(
    boundary: int,
    clusters: list[tuple[int, int]],
    cluster_starts: list[int],
) -> tuple[int, int] | None:
    index = bisect_left(cluster_starts, boundary)
    if index < len(clusters):
        cluster_start, cluster_end = clusters[index]
        if cluster_start < boundary < cluster_end:
            return cluster_start, cluster_end
    if index > 0:
        cluster_start, cluster_end = clusters[index - 1]
        if cluster_start < boundary < cluster_end:
            return cluster_start, cluster_end
    return None


def _snap_end(
    end: int,
    start: int,
    previous_end: int,
    clusters: list[tuple[int, int]],
    cluster_starts: list[int],
    max_tokens: int,
) -> int | None:
    while True:
        cluster = _containing_cluster(end, clusters, cluster_starts)
        if cluster is None:
            return end
        cluster_start, cluster_end = cluster
        if cluster_end - start <= max_tokens:
            end = cluster_end
            continue
        if cluster_start > previous_end and cluster_start > start:
            end = cluster_start
            continue
        return None


def chunk_text(
    text: str,
    page_map: Any,
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
    parser_rev: str,
    dimension: int = 1,
    chunker_revision: str = CHUNKER_REVISION,
) -> list[ChunkDraft]:
    validate_chunk_config(max_tokens, overlap_tokens)
    if dimension < 1:
        raise ChunkingError("invalid_chunk_config")
    if chunker_revision not in SUPPORTED_CHUNKER_REVISIONS:
        raise ChunkingError("invalid_chunk_config")
    ranges = _page_ranges(page_map)
    page_starts = {start for start, _, _ in ranges if start > 0}
    chunks: list[ChunkDraft] = []
    heading_total_chars = 0
    use_protected = chunker_revision == CHUNKER_REVISION
    for section in _sections(text):
        tokens = _tokens(text, section.start, section.end)
        if not tokens:
            continue
        clusters = (
            _protected_clusters(text, section.start, section.end, tokens, max_tokens)
            if use_protected
            else []
        )
        cluster_starts = [cluster[0] for cluster in clusters]
        heading_chars = len(section.heading) if section.heading is not None else 0
        boundaries = _paragraph_boundaries(text, section, tokens, page_starts)
        boundary_set = set(boundaries)
        block_boundaries = sorted(set(boundaries) | {len(tokens)})
        page_boundary_tokens = _page_boundary_tokens(tokens, ranges)
        total = len(tokens)
        start = 0
        previous_end = 0
        while previous_end < total:
            if len(chunks) >= MAX_CHUNKS_PER_GENERATION:
                raise ChunkingError("index_limit_exceeded")
            end = 0
            while True:
                limit = min(start + max_tokens, total)
                candidate_index = bisect_right(block_boundaries, limit) - 1
                if candidate_index >= 0 and block_boundaries[candidate_index] > previous_end:
                    end = block_boundaries[candidate_index]
                elif start < previous_end:
                    reconsider_limit = min(previous_end + max_tokens, total)
                    reconsider_index = bisect_right(block_boundaries, reconsider_limit) - 1
                    if reconsider_index >= 0 and block_boundaries[reconsider_index] > previous_end:
                        start = previous_end
                        end = block_boundaries[reconsider_index]
                    else:
                        end = min(start + max_tokens, total)
                else:
                    end = limit
                if end <= previous_end:
                    start = previous_end
                    end = min(start + max_tokens, total)
                if end <= previous_end:
                    raise ChunkingError("index_limit_exceeded")
                snapped_end = _snap_end(
                    end, start, previous_end, clusters, cluster_starts, max_tokens
                )
                if snapped_end is not None:
                    end = snapped_end
                    break
                if start != previous_end:
                    start = previous_end
                    continue
                break
            mandatory_overlap = 0
            if end in page_boundary_tokens and end < total and end not in boundary_set:
                can_decrement = (
                    end - 1 > previous_end
                    and end - 1 > start
                    and _containing_cluster(end - 1, clusters, cluster_starts) is None
                )
                if can_decrement:
                    end -= 1
                else:
                    mandatory_overlap = 1
            if end <= previous_end or end <= start:
                raise ChunkingError("index_limit_exceeded")
            first = tokens[start]
            last = tokens[end - 1]
            char_start = first.start
            char_end = last.end
            normalized = text[char_start:char_end]
            if not normalized:
                start = end
                previous_end = max(previous_end, end)
                continue
            if heading_total_chars + heading_chars > MAX_CHUNK_HEADING_TOTAL_CHARS:
                raise ChunkingError("index_limit_exceeded")
            heading_total_chars += heading_chars
            chunks.append(
                ChunkDraft(
                    position=len(chunks),
                    heading=section.heading,
                    page=_page_for_offset(ranges, char_start),
                    char_start=char_start,
                    char_end=char_end,
                    token_count=end - start,
                    normalized_text=normalized,
                    content_hash=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
                    parser_rev=parser_rev,
                )
            )
            if len(chunks) * dimension > MAX_EMBEDDING_VALUES_PER_GENERATION:
                raise ChunkingError("index_limit_exceeded")
            previous_end = end
            if end >= total:
                break
            overlap_used = min(overlap_tokens, max(0, end - start - 1))
            if mandatory_overlap:
                overlap_used = max(overlap_used, min(mandatory_overlap, end - start))
            next_start = end - overlap_used
            cluster = _containing_cluster(next_start, clusters, cluster_starts)
            if cluster is not None:
                next_start = min(end, cluster[1])
            start = next_start
        if len(chunks) >= MAX_CHUNKS_PER_GENERATION and previous_end < total:
            raise ChunkingError("index_limit_exceeded")
    return chunks


def validate_chunk_slice(
    text: str,
    chunks: list[ChunkDraft],
    *,
    max_tokens: int,
    overlap_tokens: int,
    parser_rev: str,
    dimension: int = 1,
    page_map: Any = None,
) -> None:
    validate_chunk_config(max_tokens, overlap_tokens)
    if len(chunks) > MAX_CHUNKS_PER_GENERATION:
        raise ValueError("Chunk limit exceeded")
    if len(chunks) * dimension > MAX_EMBEDDING_VALUES_PER_GENERATION:
        raise ValueError("Embedding value limit exceeded")
    if sum(len(chunk.heading or "") for chunk in chunks) > MAX_CHUNK_HEADING_TOTAL_CHARS:
        raise ValueError("Chunk heading metadata limit exceeded")
    tokens = [(match.start(), match.end()) for match in TOKEN_RE.finditer(text)]
    sections = _sections(text)
    start_index = {start: index for index, (start, _) in enumerate(tokens)}
    end_index = {end: index + 1 for index, (_, end) in enumerate(tokens)}
    ranges = _page_ranges(page_map)
    previous_start_token = 0
    previous_end_token = 0
    for index, chunk in enumerate(chunks):
        if chunk.position != index:
            raise ValueError("Chunk positions must be contiguous")
        if chunk.token_count <= 0 or chunk.token_count > max_tokens:
            raise ValueError("Chunk token count is invalid")
        if chunk.char_end <= chunk.char_start or chunk.char_end > len(text):
            raise ValueError("Chunk offsets are invalid")
        if chunk.normalized_text != text[chunk.char_start : chunk.char_end]:
            raise ValueError("Chunk text does not match offsets")
        if hashlib.sha256(chunk.normalized_text.encode("utf-8")).hexdigest() != chunk.content_hash:
            raise ValueError("Chunk hash mismatch")
        if chunk.parser_rev != parser_rev:
            raise ValueError("Chunk parser revision mismatch")
        if chunk.page != _page_for_offset(ranges, chunk.char_start):
            raise ValueError("Chunk page mismatch")
        chunk_start_token = start_index.get(chunk.char_start)
        chunk_end_token = end_index.get(chunk.char_end)
        if chunk_start_token is None or chunk_end_token is None:
            raise ValueError("Chunk offsets must align to token boundaries")
        if chunk_end_token - chunk_start_token != chunk.token_count:
            raise ValueError("Chunk token count does not match text")
        first_token_start = tokens[chunk_start_token][0]
        last_token_start = tokens[chunk_end_token - 1][0]
        first_section = next(
            (section for section in sections if section.start <= first_token_start < section.end),
            None,
        )
        last_section = next(
            (section for section in sections if section.start <= last_token_start < section.end),
            None,
        )
        if first_section is None or last_section is None or first_section is not last_section:
            raise ValueError("Chunk spans sections")
        if chunk.heading != first_section.heading:
            raise ValueError("Chunk heading mismatch")
        if index == 0:
            if chunk_start_token != 0:
                raise ValueError("Chunk slice must start at first token")
        else:
            if chunk_start_token < previous_start_token:
                raise ValueError("Chunk starts must not move backwards")
            if chunk_start_token > previous_end_token:
                raise ValueError("Chunk slice has a gap")
            if previous_end_token - chunk_start_token > max(overlap_tokens, 1):
                raise ValueError("Chunk overlap exceeds configured overlap")
            if chunk_end_token <= previous_end_token:
                raise ValueError("Chunk end must strictly increase")
        previous_start_token = chunk_start_token
        previous_end_token = chunk_end_token
    if tokens and previous_end_token != len(tokens):
        raise ValueError("Chunk slice does not cover all tokens")
    if not tokens and chunks:
        raise ValueError("Empty text cannot produce chunks")


__all__ = [
    "CHUNKER_REVISION",
    "CHUNK_NORMALIZATION_ID",
    "ChunkingError",
    "ChunkDraft",
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_OVERLAP_TOKENS",
    "MAX_CHUNKS_PER_GENERATION",
    "MAX_EMBEDDING_VALUES_PER_GENERATION",
    "MAX_MAX_TOKENS",
    "MAX_OVERLAP_TOKENS",
    "MIN_MAX_TOKENS",
    "TOKENIZER_ID",
    "chunk_text",
    "validate_chunk_config",
    "validate_chunk_slice",
]
