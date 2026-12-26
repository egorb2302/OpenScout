import re

CONTACT_OMITTED = "[contact omitted]"
EMAIL_RE = re.compile(r"(?<![\w.%+-])[\w.%+-]+@[\w-]+(?:\.[\w-]+)*")
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
SCHEMELESS_URL_RE = re.compile(
    r"(?<![\w.-])(?:[A-Za-z0-9_-]+\.)+[A-Za-z0-9-]{2,}(?::\d{1,5})?[/?][^\s]+",
    re.IGNORECASE,
)
CONTACT_URL_RE = re.compile(
    r"(?i)(?<![\w.-])(?:https?://)?(?:[A-Za-z0-9_-]+\.)*(?:t\.me|telegram\.me)"
    r"(?::\d{1,5})?(?:[/?][^\s<>()\[\]\"']*)?|"
    r"tg://[^\s<>()\[\]\"']+|"
    r"(?<![\w.-])(?:https?://)?(?:[A-Za-z0-9_-]+\.)*(?:wa\.me|wa\.link|"
    r"whatsapp\.com|signal\.me|m\.me|vk\.com|instagram\.com|facebook\.com|fb\.com|"
    r"x\.com|twitter\.com|teams\.microsoft\.com|teams\.live\.com|"
    r"join\.slack\.com|slack\.com|calendly\.com|cal\.com|doodle\.com|"
    r"zoom\.us|zoom\.com|meet\.google\.com|jit\.si|whereby\.com|webex\.com|"
    r"bluejeans\.com|gotomeeting\.com|"
    r"linkedin\.com(?::\d{1,5})?/(?:in|pub)|discord\.gg|"
    r"discord\.com(?::\d{1,5})?/invite)"
    r"(?::\d{1,5})?[/?][^\s<>()\[\]\"']+|"
    r"(?:skype|msteams):[^\s<>()\[\]\"']+"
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


def contact_spans(text: str) -> list[tuple[int, int, bool]]:
    spans: list[tuple[int, int, bool]] = []
    for pattern in (CONTACT_URL_RE, URL_RE, SCHEMELESS_URL_RE, EMAIL_RE, HANDLE_RE):
        spans.extend((match.start(), match.end(), False) for match in pattern.finditer(text))
    for match in PHONE_RE.finditer(text):
        digits = _digit_count(match.group(0))
        if digits >= 10:
            spans.append((match.start(), match.end(), False))
        elif digits >= SHORT_PHONE_FLOOR:
            prefix = text[max(0, match.start() - 60) : match.start()]
            if PHONE_CONTEXT_RE.search(prefix):
                spans.append((match.start(), match.end(), True))
    merged: list[tuple[int, int, bool]] = []
    for start, end, needs_context in sorted(spans, key=lambda item: (item[0], item[1])):
        if merged and start < merged[-1][1]:
            prev_start, prev_end, prev_needs = merged[-1]
            merged[-1] = (prev_start, max(prev_end, end), prev_needs or needs_context)
        else:
            merged.append((start, end, needs_context))
    return merged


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
                prefix = text[max(quote_start, start - 60) : start]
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
    phone_source = ""

    def phone_replacement(match: re.Match[str]) -> str:
        digits = _digit_count(match.group(0))
        if digits >= 10:
            return CONTACT_OMITTED
        if digits >= SHORT_PHONE_FLOOR:
            prefix = phone_source[max(0, match.start() - 60) : match.start()]
            if PHONE_CONTEXT_RE.search(prefix):
                return CONTACT_OMITTED
        return match.group(0)

    result = URL_RE.sub(CONTACT_OMITTED, value)
    result = SCHEMELESS_URL_RE.sub(CONTACT_OMITTED, result)
    result = CONTACT_URL_RE.sub(CONTACT_OMITTED, result)
    result = EMAIL_RE.sub(CONTACT_OMITTED, result)
    phone_source = result
    result = PHONE_RE.sub(phone_replacement, phone_source)
    return HANDLE_RE.sub(CONTACT_OMITTED, result)
