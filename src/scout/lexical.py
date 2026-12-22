import hashlib
import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass
from typing import Any

LEXICAL_NORMALIZATION_REV = "scout-lexical-v1"
MAX_LEXICAL_QUERY_TERMS = 32
MAX_LEXICAL_TERM_BYTES = 256
MAX_LEXICAL_SPAN_BYTES = 200
MAX_SEARCH_HEADING_CHARS = 500
MAX_LEXICAL_CHUNK_TOKENS = 4096
MAX_LEXICAL_CHUNK_BYTES = 131_072

QUESTION_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "you",
        "your",
        "в",
        "во",
        "где",
        "для",
        "до",
        "же",
        "за",
        "и",
        "из",
        "или",
        "как",
        "какая",
        "какие",
        "какой",
        "который",
        "которая",
        "которые",
        "ли",
        "мне",
        "меня",
        "мой",
        "мои",
        "моих",
        "на",
        "над",
        "не",
        "но",
        "о",
        "об",
        "от",
        "по",
        "под",
        "при",
        "про",
        "с",
        "со",
        "у",
        "что",
        "чтобы",
        "это",
        "я",
    }
)
WORD_RE = re.compile(r"\w+", re.UNICODE)

PROTECTED_TERMS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "c#": (("tcsharp",), ("tcsharp",)),
    "c++": (("tcplusplus",), ("tcplusplus",)),
    "f#": (("tfsharp",), ("tfsharp",)),
    ".net": (("tdotnet",), ("tdotnet",)),
    "asp.net": (("taspdotnet",), ("taspdotnet", "tdotnet")),
    "vb.net": (("tvbnet",), ("tvbnet", "tdotnet")),
    "ado.net": (("tadonet",), ("tadonet", "tdotnet")),
}
PUNCT_CHARS = frozenset("+#./-_|&")
TRIM_LEADING = frozenset("-/|&")
TRIM_TRAILING = frozenset(".-/|&")
COMBINING_CATEGORIES = frozenset({"Mn", "Mc", "Me"})


@dataclass(frozen=True, slots=True)
class LexicalSpan:
    start: int
    end: int
    kind: str
    display: str
    primary: tuple[str, ...]
    expanded: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "kind": self.kind,
            "display": self.display,
            "primary": list(self.primary),
            "expanded": list(self.expanded),
            "alternatives": sorted(set(self.expanded)),
        }


def _is_word_char(char: str) -> bool:
    category = unicodedata.category(char)
    return category.startswith("L") or category == "Nd"


def _is_word_or_mark(char: str) -> bool:
    return _is_word_char(char) or unicodedata.category(char) in COMBINING_CATEGORIES


def _is_valid_canonical_token(token: str) -> bool:
    if not token or token[0] not in {"w", "t", "p"}:
        return False
    remainder = token[1:]
    return bool(remainder) and all(_is_word_char(char) for char in remainder)


def _canonical_word(raw: str) -> tuple[str | None, bool]:
    value = unicodedata.normalize("NFC", raw.lower())
    value = "".join(
        char for char in value if unicodedata.category(char) not in COMBINING_CATEGORIES
    )
    value = unicodedata.normalize("NFC", value)
    if not value or not all(_is_word_char(char) for char in value):
        return None, False
    token = "w" + value
    if len(token.encode("utf-8")) > MAX_LEXICAL_TERM_BYTES:
        return None, True
    if not _is_valid_canonical_token(token):
        return None, False
    return token, False


def _protected_span(raw: str, start: int, end: int) -> LexicalSpan:
    primary, expanded = PROTECTED_TERMS[raw.lower()]
    return LexicalSpan(
        start=start,
        end=end,
        kind="tech",
        display=raw.lower(),
        primary=primary,
        expanded=expanded,
    )


def _word_span(raw: str, start: int, end: int) -> tuple[list[LexicalSpan], int]:
    token, oversized = _canonical_word(raw)
    if token is None:
        return [], 1 if oversized else 0
    return [
        LexicalSpan(
            start=start,
            end=end,
            kind="word",
            display=token[1:],
            primary=(token,),
            expanded=(token,),
        )
    ], 0


def _generic_span(raw: str, start: int, end: int) -> tuple[list[LexicalSpan], int]:
    if len(raw.encode("utf-8")) > MAX_LEXICAL_SPAN_BYTES:
        return [], 1
    lowered = raw.lower()
    digest = hashlib.sha256(lowered.encode("utf-8")).hexdigest()[:32]
    canonical = "p" + digest
    components: list[str] = []
    seen: set[str] = set()
    index = 0
    length = len(raw)
    while index < length:
        if not _is_word_or_mark(raw[index]):
            index += 1
            continue
        begin = index
        while index < length and _is_word_or_mark(raw[index]):
            index += 1
        token, _ = _canonical_word(raw[begin:index])
        if token is not None and token not in seen:
            seen.add(token)
            components.append(token)
    expanded = (canonical, *components)
    return [
        LexicalSpan(
            start=start,
            end=end,
            kind="generic",
            display=raw.lower(),
            primary=(canonical,),
            expanded=expanded,
        )
    ], 0


def _simple_spans(raw: str, start: int) -> tuple[list[LexicalSpan], int]:
    if not raw or not any(_is_word_char(char) for char in raw):
        return [], 0
    if all(_is_word_or_mark(char) for char in raw):
        return _word_span(raw, start, start + len(raw))
    return _generic_span(raw, start, start + len(raw))


def _split_offsets(text: str, separators: str) -> list[tuple[int, int, str]]:
    parts: list[tuple[int, int, str]] = []
    last = 0
    for index, char in enumerate(text):
        if char in separators:
            if index > last:
                parts.append((last, index, text[last:index]))
            last = index + 1
    if last < len(text):
        parts.append((last, len(text), text[last:]))
    return parts


def _classify_segment(part: str, offset: int) -> tuple[list[LexicalSpan], bool, int]:
    lowered = part.lower()
    if lowered in PROTECTED_TERMS:
        return [_protected_span(part, offset, offset + len(part))], True, 0
    if "-" in part:
        components = _split_offsets(part, "-")
        protected_flags = [component.lower() in PROTECTED_TERMS for _, _, component in components]
        if any(protected_flags):
            spans: list[LexicalSpan] = []
            oversized = 0
            index = 0
            while index < len(components):
                begin, end, component = components[index]
                if protected_flags[index]:
                    spans.append(_protected_span(component, offset + begin, offset + end))
                    index += 1
                    continue
                group_end = index
                while group_end + 1 < len(components) and not protected_flags[group_end + 1]:
                    group_end += 1
                joined_end = components[group_end][1]
                joined = part[begin:joined_end]
                simple, over = _simple_spans(joined, offset + begin)
                spans.extend(simple)
                oversized += over
                index = group_end + 1
            return spans, True, oversized
    spans, oversized = _simple_spans(part, offset)
    return spans, False, oversized


def _classify_token(raw: str, start: int) -> tuple[list[LexicalSpan], int]:
    if len(raw.encode("utf-8")) > MAX_LEXICAL_SPAN_BYTES and any(
        char in PUNCT_CHARS for char in raw
    ):
        return [], 1
    lowered = raw.lower()
    if lowered in PROTECTED_TERMS:
        return [_protected_span(raw, start, start + len(raw))], 0
    segments = _split_offsets(raw, "/|&")
    if len(segments) > 1:
        parsed: list[LexicalSpan] = []
        any_protected = False
        oversized = 0
        for segment_start, _, segment in segments:
            spans, is_protected, over = _classify_segment(segment, start + segment_start)
            parsed.extend(spans)
            any_protected = any_protected or is_protected
            oversized += over
        if any_protected:
            return parsed, oversized
    spans, _, oversized = _classify_segment(raw, start)
    return spans, oversized


def analyze_text(text: str) -> tuple[list[LexicalSpan], int]:
    spans: list[LexicalSpan] = []
    oversized = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if not (_is_word_or_mark(char) or char in PUNCT_CHARS):
            index += 1
            continue
        begin = index
        while index < length and (_is_word_or_mark(text[index]) or text[index] in PUNCT_CHARS):
            index += 1
        end = index
        while begin < end and text[begin] in TRIM_LEADING:
            begin += 1
        while end > begin and text[end - 1] in TRIM_TRAILING:
            end -= 1
        if begin >= end:
            continue
        raw = text[begin:end]
        if not any(_is_word_char(ch) for ch in raw) and raw.lower() not in PROTECTED_TERMS:
            continue
        token_spans, over = _classify_token(raw, begin)
        spans.extend(token_spans)
        oversized += over
    return spans, oversized


def searchable_heading(heading: str | None) -> str:
    if heading is None or len(heading) > MAX_SEARCH_HEADING_CHARS:
        return ""
    return heading


def span_from_payload(payload: dict[str, Any]) -> LexicalSpan:
    return LexicalSpan(
        start=int(payload["start"]),
        end=int(payload["end"]),
        kind=str(payload.get("kind", "")),
        display=str(payload.get("display", "")),
        primary=tuple(payload.get("primary", ())),
        expanded=tuple(payload.get("expanded", ())),
    )


def tokens_for_spans(
    spans: list[LexicalSpan] | list[dict[str, Any]], field: str = "expanded"
) -> list[str]:
    tokens: list[str] = []
    for span in spans:
        values = span.get(field, []) if isinstance(span, dict) else getattr(span, field)
        tokens.extend(str(value) for value in values)
    return tokens


def spans_in_range(
    spans: list[LexicalSpan],
    starts: list[int],
    char_start: int,
    char_end: int,
) -> list[LexicalSpan]:
    index = bisect_left(starts, char_start)
    result: list[LexicalSpan] = []
    length = len(spans)
    while index < length and spans[index].start < char_end:
        span = spans[index]
        if span.end <= char_end:
            result.append(span)
        index += 1
    return result


def build_lexical_payload(
    heading_spans: list[LexicalSpan],
    body_spans: list[LexicalSpan],
) -> tuple[str, dict[str, Any]]:
    tokens: list[str] = []
    kept_heading: list[LexicalSpan] = []
    kept_body: list[LexicalSpan] = []
    total_bytes = 0
    for target, source in ((kept_heading, heading_spans), (kept_body, body_spans)):
        for span in source:
            expanded = [str(token) for token in span.expanded]
            if not expanded:
                continue
            new_count = len(tokens) + len(expanded)
            added_bytes = sum(len(token.encode("utf-8")) for token in expanded)
            if tokens:
                added_bytes += 1
            added_bytes += len(expanded) - 1
            if (
                new_count > MAX_LEXICAL_CHUNK_TOKENS
                or total_bytes + added_bytes > MAX_LEXICAL_CHUNK_BYTES
            ):
                payload = {
                    "heading": [item.as_dict() for item in kept_heading],
                    "body": [item.as_dict() for item in kept_body],
                }
                return " ".join(tokens), payload
            tokens.extend(expanded)
            total_bytes += added_bytes
            target.append(span)
    payload = {
        "heading": [item.as_dict() for item in kept_heading],
        "body": [item.as_dict() for item in kept_body],
    }
    return " ".join(tokens), payload


def quick_document_text(heading: str | None, normalized_text: str) -> tuple[str, dict[str, Any]]:
    heading_text = searchable_heading(heading)
    heading_spans, _ = analyze_text(heading_text) if heading_text else ([], 0)
    body_spans, _ = analyze_text(normalized_text)
    return build_lexical_payload(heading_spans, body_spans)


def build_chunk_lexical_metadata(
    source_text: str,
    chunks: list[Any],
) -> list[tuple[str, dict[str, Any]]]:
    source_spans, _ = analyze_text(source_text)
    source_starts = [span.start for span in source_spans]
    results: list[tuple[str, dict[str, Any]]] = []
    for chunk in chunks:
        heading_text = searchable_heading(getattr(chunk, "heading", None))
        heading_spans, _ = analyze_text(heading_text) if heading_text else ([], 0)
        char_start = int(chunk.char_start)
        char_end = int(chunk.char_end)
        body_spans = spans_in_range(source_spans, source_starts, char_start, char_end)
        results.append(build_lexical_payload(heading_spans, body_spans))
    return results


def lexical_document_text_v1(heading: str | None, normalized_text: str) -> str:
    return quick_document_text(heading, normalized_text)[0]


def lexical_document_tokens(text: str) -> list[str]:
    spans, _ = analyze_text(text)
    return tokens_for_spans(spans)


def lexical_primary_tokens(text: str) -> list[str]:
    spans, _ = analyze_text(text)
    return tokens_for_spans(spans, "primary")


def query_term_details(text: str) -> tuple[list[tuple[str, str]], bool, int]:
    spans, oversized = analyze_text(text)
    details: list[tuple[str, str]] = []
    seen: set[str] = set()
    for span in spans:
        if span.kind == "word" and span.display in QUESTION_STOPWORDS:
            continue
        for token in span.primary:
            if token in seen:
                continue
            seen.add(token)
            details.append((token, span.display))
    truncated = len(details) > MAX_LEXICAL_QUERY_TERMS
    return details[:MAX_LEXICAL_QUERY_TERMS], truncated, oversized


def query_terms(text: str) -> tuple[list[str], bool, int]:
    details, truncated, oversized = query_term_details(text)
    return [token for token, _ in details], truncated, oversized


def query_display_terms(text: str) -> list[tuple[str, str]]:
    details, _, _ = query_term_details(text)
    return details


def query_spans(text: str) -> list[LexicalSpan]:
    spans, _ = analyze_text(text)
    return spans


def stored_spans_from_payload(
    payload: dict[str, Any] | None,
    field: str,
) -> list[LexicalSpan]:
    if not isinstance(payload, dict):
        return []
    entries = payload.get(field)
    if not isinstance(entries, list):
        return []
    spans: list[LexicalSpan] = []
    for entry in entries:
        if isinstance(entry, dict):
            spans.append(span_from_payload(entry))
    return spans


__all__ = [
    "LEXICAL_NORMALIZATION_REV",
    "LexicalSpan",
    "MAX_LEXICAL_CHUNK_BYTES",
    "MAX_LEXICAL_CHUNK_TOKENS",
    "MAX_LEXICAL_QUERY_TERMS",
    "MAX_LEXICAL_SPAN_BYTES",
    "MAX_LEXICAL_TERM_BYTES",
    "MAX_SEARCH_HEADING_CHARS",
    "QUESTION_STOPWORDS",
    "WORD_RE",
    "analyze_text",
    "build_chunk_lexical_metadata",
    "build_lexical_payload",
    "lexical_document_text_v1",
    "lexical_document_tokens",
    "lexical_primary_tokens",
    "query_display_terms",
    "query_spans",
    "query_term_details",
    "query_terms",
    "quick_document_text",
    "searchable_heading",
    "span_from_payload",
    "spans_in_range",
    "stored_spans_from_payload",
    "tokens_for_spans",
]
