import re

CONTACT_OMITTED = "[contact omitted]"
EMAIL_RE = re.compile(r"(?<![\w.%+-])[\w.%+-]+@[\w-]+(?:\.[\w-]+)*")
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
SCHEMELESS_URL_RE = re.compile(
    r"(?<![\w.-])(?:[A-Za-z0-9_-]+\.)+[A-Za-z]{2,}(?::\d{1,5})?[/?][^\s]+",
    re.IGNORECASE,
)
TECH_DOTTED_HOSTS = frozenset(
    {
        "asp.net",
        "vb.net",
        "ado.net",
        "dot.net",
        "ml.net",
        "node.js",
        "react.js",
        "vue.js",
        "next.js",
        "nuxt.js",
        "angular.js",
        "ember.js",
        "backbone.js",
        "express.js",
        "svelte.js",
        "alpine.js",
        "d3.js",
        "three.js",
        "chart.js",
    }
)
TECH_PATH_WORDS = frozenset(
    {
        "ai",
        "airflow",
        "angular",
        "api",
        "asp.net",
        "aws",
        "azure",
        "c#",
        "c++",
        "cpp",
        "csharp",
        "css",
        "dbt",
        "devops",
        "docker",
        "dotnet",
        ".net",
        "express",
        "fastapi",
        "gcp",
        "git",
        "go",
        "graphql",
        "html",
        "java",
        "javascript",
        "jest",
        "kafka",
        "kotlin",
        "kubernetes",
        "langchain",
        "langgraph",
        "linux",
        "ml",
        "ml.net",
        "mongodb",
        "nextjs",
        "node.js",
        "nodejs",
        "numpy",
        "nuxt",
        "pandas",
        "php",
        "playwright",
        "postgres",
        "postgresql",
        "pytest",
        "python",
        "pytorch",
        "rag",
        "react",
        "redis",
        "rest",
        "rust",
        "sass",
        "svelte",
        "spark",
        "sql",
        "tailwind",
        "tensorflow",
        "typescript",
        "vite",
        "vue",
        "webpack",
    }
)
CONTACT_URL_RE = re.compile(
    r"(?i)(?<![\w.-])(?:https?://)?(?:[A-Za-z0-9_-]+\.)*(?:t\.me|telegram\.me)"
    r"(?::\d{1,5})?(?:[/?][^\s<>()\[\]\"']*)?|"
    r"tg://[^\s]+|"
    r"mailto:[^\s]+|"
    r"(?<![\w.-])(?:https?://)?(?:[A-Za-z0-9_-]+\.)*(?:wa\.me|wa\.link|"
    r"whatsapp\.com|signal\.me|m\.me|vk\.com|instagram\.com|facebook\.com|fb\.com|"
    r"x\.com|twitter\.com|teams\.microsoft\.com|teams\.live\.com|"
    r"join\.slack\.com|slack\.com|calendly\.com|cal\.com|doodle\.com|"
    r"zoom\.us|zoom\.com|meet\.google\.com|jit\.si|whereby\.com|webex\.com|"
    r"bluejeans\.com|gotomeeting\.com|"
    r"linkedin\.com(?::\d{1,5})?/(?:in|pub)|discord\.gg|"
    r"discord\.com(?::\d{1,5})?/invite)"
    r"(?::\d{1,5})?[/?][^\s<>()\[\]\"']+|"
    r"(?:skype|msteams):[^\s]+"
)
HANDLE_RE = re.compile(r"(?<![\w.])@[A-Za-z0-9_]{2,}(?:\.[A-Za-z0-9_]+)*")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s()./\-\u2010-\u2015\u2212]{5,}\d)(?!\d)")
PHONE_CONTEXT_RE = re.compile(
    r"(?:contact|phone|tel(?:ephone)?|call|mobile|cell|whatsapp|signal|telegram|reach|"
    r"text|sms|number|dial|ring|ping|find|контакт\w*|телефон\w*|тел\.?|звон\w*|"
    r"моб\w*|сот\w*)[^\n]{0,40}$",
    re.IGNORECASE,
)
SHORT_PHONE_FLOOR = 7


def _digit_count(value: str) -> int:
    return sum(1 for char in value if char.isdigit())


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _schemeless_url_allowed(raw: str) -> bool:
    parsed = re.match(
        r"(?i)((?:[A-Za-z0-9_-]+\.)+[A-Za-z]{2,})(?::\d{1,5})?[/?]([^\s]*)",
        raw,
    )
    if parsed is None:
        return False
    host = parsed.group(1).lower()
    path = parsed.group(2)
    if host.endswith(".js") or host in TECH_DOTTED_HOSTS:
        first_path = re.split(r"[/?]", path, maxsplit=1)[0].strip(".,;:()[]{}'\"")
        return first_path.lower() not in TECH_PATH_WORDS
    return True


def _masked_and_normalized(
    text: str,
    spans: list[tuple[int, int]],
) -> tuple[str, str, list[int]]:
    masked_chars = list(text)
    normalized_chars: list[str] = []
    orig_to_norm = [0] * (len(text) + 1)
    cursor = 0
    for start, end in spans:
        for index in range(start, end):
            if masked_chars[index] != "\n":
                masked_chars[index] = " "
        while cursor < start:
            orig_to_norm[cursor] = len(normalized_chars)
            normalized_chars.append(text[cursor])
            cursor += 1
        while cursor < end:
            orig_to_norm[cursor] = len(normalized_chars)
            cursor += 1
        normalized_chars.append(" ")
        orig_to_norm[cursor] = len(normalized_chars)
        cursor = end
    while cursor < len(text):
        orig_to_norm[cursor] = len(normalized_chars)
        normalized_chars.append(text[cursor])
        cursor += 1
    orig_to_norm[len(text)] = len(normalized_chars)
    return "".join(masked_chars), "".join(normalized_chars), orig_to_norm


def contact_spans(text: str) -> list[tuple[int, int, bool]]:
    base_intervals: list[tuple[int, int]] = []
    for pattern in (CONTACT_URL_RE, URL_RE, EMAIL_RE, HANDLE_RE):
        base_intervals.extend((match.start(), match.end()) for match in pattern.finditer(text))
    for match in SCHEMELESS_URL_RE.finditer(text):
        if _schemeless_url_allowed(match.group(0)):
            base_intervals.append((match.start(), match.end()))
    base_spans = _merge_intervals(base_intervals)
    spans: list[tuple[int, int, bool]] = [(start, end, False) for start, end in base_spans]
    if not base_spans:
        masked, normalized, orig_to_norm = _masked_and_normalized(text, [])
        segments = [(0, len(text))]
    else:
        masked, normalized, orig_to_norm = _masked_and_normalized(text, base_spans)
        segments = []
        cursor = 0
        for start, end in base_spans:
            if cursor < start:
                segments.append((cursor, start))
            cursor = end
        if cursor < len(text):
            segments.append((cursor, len(text)))
    for seg_start, seg_end in segments:
        for match in PHONE_RE.finditer(masked, seg_start, seg_end):
            start, end = match.start(), match.end()
            digits = _digit_count(match.group(0))
            if digits >= 10:
                spans.append((start, end, False))
            elif digits >= SHORT_PHONE_FLOOR:
                norm_pos = orig_to_norm[start]
                window_start = max(0, norm_pos - 80)
                if PHONE_CONTEXT_RE.search(normalized[window_start:norm_pos]):
                    spans.append((start, end, True))
    merged: list[tuple[int, int, bool]] = []
    for start, end, needs_context in sorted(spans, key=lambda item: (item[0], item[1])):
        if merged and start < merged[-1][1]:
            prev_start, prev_end, prev_needs = merged[-1]
            merged[-1] = (prev_start, max(prev_end, end), prev_needs or needs_context)
        else:
            merged.append((start, end, needs_context))
    return merged


def _masked_prefix_from_spans(
    text: str,
    prefix_start: int,
    end: int,
    spans: list[tuple[int, int, bool]],
) -> str:
    pieces: list[str] = []
    cursor = prefix_start
    for start, span_end, _ in spans:
        if span_end <= prefix_start:
            continue
        if start >= end:
            break
        if start > cursor:
            pieces.append(text[cursor : min(start, end)])
        pieces.append(" ")
        cursor = max(cursor, min(span_end, end))
    if cursor < end:
        pieces.append(text[cursor:end])
    return "".join(pieces)[-80:]


def trim_quote_contacts(
    text: str,
    quote_start: int,
    quote_end: int,
    match_start: int,
    match_end: int,
    max_chars: int,
    spans: list[tuple[int, int, bool]] | None = None,
) -> tuple[int, int]:
    contact_spans_list = spans if spans is not None else contact_spans(text)
    changed = True
    remaining_passes = len(contact_spans_list) * 2 + 4
    while changed and remaining_passes > 0:
        changed = False
        remaining_passes -= 1
        for start, end, needs_context in contact_spans_list:
            if end <= quote_start or start >= quote_end:
                continue
            full_inside = quote_start <= start and end <= quote_end
            if full_inside:
                if not needs_context:
                    continue
                prefix = _masked_prefix_from_spans(text, quote_start, start, contact_spans_list)
                if PHONE_CONTEXT_RE.search(prefix):
                    continue
            if end <= match_start:
                if end != quote_start:
                    quote_start = end
                    changed = True
                    break
                continue
            if start >= match_end:
                if start != quote_end:
                    quote_end = start
                    changed = True
                    break
                continue
            new_start = min(quote_start, start)
            new_end = max(quote_end, end)
            if new_end - new_start <= max_chars and (
                new_start != quote_start or new_end != quote_end
            ):
                quote_start, quote_end = new_start, new_end
                changed = True
                break
    while quote_start < match_start and quote_start < quote_end and text[quote_start].isspace():
        quote_start += 1
    while quote_end > match_end and quote_end > quote_start and text[quote_end - 1].isspace():
        quote_end -= 1
    if quote_start > match_start:
        quote_start = match_start
    if quote_end < match_end:
        quote_end = match_end
    return quote_start, quote_end


def redact_contacts(value: str) -> str:
    spans = contact_spans(value)
    if not spans:
        return value
    parts: list[str] = []
    last = 0
    for start, end, _ in spans:
        parts.append(value[last:start])
        parts.append(CONTACT_OMITTED)
        last = end
    parts.append(value[last:])
    return "".join(parts)
