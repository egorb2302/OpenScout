import html
import re
import unicodedata
from ipaddress import IPv6Address

CONTACT_OMITTED = "[contact omitted]"
EMAIL_RE = re.compile(r"(?<![\w.%+-])[\w.%+-]+@[\w-]+(?:\.[\w-]+)*")
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
IPV4_FULL_RE = re.compile(r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}")
IPV4_SUFFIX_RE = re.compile(r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}\.?$")
RAW_IPV6_HOST_RE = re.compile(r"(?:[0-9A-Fa-f]{1,4}:){2,}[0-9A-Fa-f]{0,4}")
PROTOCOL_ENTITIES = ("&quot;", "&#34;", "&apos;", "&#39;")
HTML_ENTITY_RE = re.compile(r"&(?:[A-Za-z][A-Za-z0-9]{1,31}|#[0-9]{1,7}|#[xX][0-9A-Fa-f]{1,6});")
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
        "airflow",
        "angular",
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
        "express.js",
        "fastapi",
        "core",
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
        "less",
        "linux",
        "ml.net",
        "mongodb",
        "nestjs",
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


def _domain_label_valid(label: str) -> bool:
    if not label or label.startswith("-") or label.endswith("-"):
        return False
    if unicodedata.category(label[0])[0] not in {"L", "N"}:
        return False
    for char in label:
        if unicodedata.category(char)[0] in {"L", "N", "M"} or char in "-_":
            continue
        return False
    return True


def _normalize_domain_dots(host: str) -> str:
    return host.replace("\u3002", ".").replace("\uff0e", ".").replace("\uff61", ".")


def _is_ipv4_host(host: str) -> bool:
    return IPV4_FULL_RE.fullmatch(host.rstrip(".")) is not None


def _valid_domain_suffix_start(host: str, *, allow_single_label: bool = False) -> int | None:
    host = _normalize_domain_dots(host)
    end = len(host)
    if end and host[-1] == ".":
        end -= 1
    labels: list[tuple[int, int]] = []
    start = 0
    for index in range(end):
        if host[index] == ".":
            labels.append((start, index))
            start = index + 1
    labels.append((start, end))
    if len(labels) < 2:
        if allow_single_label and len(labels) == 1:
            label_start, label_end = labels[0]
            label = host[label_start:label_end]
            if _domain_label_valid(label):
                return label_start
            candidate = 0
            for index, char in enumerate(label):
                if unicodedata.category(char)[0] in {"L", "N", "M"} or char in "-_":
                    continue
                candidate = index + 1
            while candidate < len(label) and unicodedata.category(label[candidate])[0] not in {
                "L",
                "N",
            }:
                candidate += 1
            if (
                candidate < len(label)
                and _domain_label_valid(label[candidate:])
                and unicodedata.category(label[candidate])[0] in {"L", "N"}
            ):
                return label_start + candidate
        return None
    tld_start, tld_end = labels[-1]
    tld = host[tld_start:tld_end]
    if not _domain_label_valid(tld) or (
        unicodedata.category(tld[0])[0] != "L" and not allow_single_label
    ):
        return None
    invalid_index: int | None = None
    for index, (label_start, label_end) in enumerate(labels[:-1]):
        if not _domain_label_valid(host[label_start:label_end]):
            invalid_index = index
    if invalid_index is None:
        return 0
    label_start, label_end = labels[invalid_index]
    segment = host[label_start:label_end]
    candidate = 0
    for index, char in enumerate(segment):
        if unicodedata.category(char)[0] in {"L", "N", "M"} or char in "-_":
            continue
        candidate = index + 1
    while candidate < len(segment) and unicodedata.category(segment[candidate])[0] not in {
        "L",
        "N",
    }:
        candidate += 1
    if candidate < len(segment) and _domain_label_valid(segment[candidate:]):
        return label_start + candidate
    if invalid_index + 1 < len(labels) - 1:
        return labels[invalid_index + 1][0]
    return None


def _valid_port(port: str) -> int | None:
    if not port or not port.isascii() or not port.isdigit():
        return None
    normalized = port.lstrip("0")
    if not normalized:
        return 0
    if len(normalized) > 5:
        return None
    return int(normalized)


def _valid_bracket_ipv6(content: str) -> bool:
    try:
        IPv6Address(content)
    except ValueError:
        return False
    return True


def _split_schemeless_url(
    raw: str, *, allow_single_label: bool = False
) -> tuple[str, str | None, str, str, int] | None:
    depth = 0
    separator_index = -1
    for index, char in enumerate(raw):
        if char == "[":
            depth += 1
        elif char == "]" and depth > 0:
            depth -= 1
        elif depth == 0 and char in "/?#":
            separator_index = index
            break
    if separator_index < 0:
        return None
    authority = raw[:separator_index]
    separator = raw[separator_index]
    path = raw[separator_index + 1 :]
    port: str | None = None
    if authority.startswith("["):
        closing = authority.find("]")
        if closing < 0:
            return None
        host = authority[1:closing]
        if not _valid_bracket_ipv6(host):
            return None
        suffix = authority[closing + 1 :]
        if suffix:
            if not suffix.startswith(":"):
                return None
            port = suffix[1:]
    else:
        colons = authority.count(":")
        if colons > 1:
            host = authority
        elif colons == 1:
            host, port = authority.split(":", 1)
        else:
            host = authority
    if not host:
        return None
    if port == "":
        port = None
    if port is not None and _valid_port(port) is None:
        return None
    normalized_host = _normalize_domain_dots(host)
    host_lower = normalized_host.lower()
    if host_lower.startswith("[") or ":" in host_lower or _is_ipv4_host(host_lower):
        return host_lower, port, separator, path, 0
    host_start = _valid_domain_suffix_start(normalized_host, allow_single_label=allow_single_label)
    if host_start is None:
        return None
    return normalized_host[host_start:].lower(), port, separator, path, host_start


def _schemeless_candidate(raw: str, *, allow_single_label: bool = False) -> tuple[bool, int | None]:
    parsed = _split_schemeless_url(raw, allow_single_label=allow_single_label)
    if parsed is None:
        return False, None
    host, port, separator, path, trim = parsed
    if (
        host.startswith("[")
        or ":" in host
        or _is_ipv4_host(host)
        or port is not None
        or separator != "/"
    ):
        return True, trim
    host_clean = host.rstrip(".")
    if host_clean.endswith(".js") or host_clean in TECH_DOTTED_HOSTS:
        cleaned = _clean_tech_path(path)
        parts = [part for part in re.split(r"[,/;]", cleaned) if part]
        tech_chain = bool(parts) and all(
            re.fullmatch(r"[A-Za-z0-9+#.]+", part) and part.lower() in TECH_PATH_WORDS
            for part in parts
        )
        if tech_chain:
            return True, None
    return True, trim


def _bracket_host_start(authority: str) -> int | None:
    end = len(authority)
    last_colon = authority.rfind(":")
    if last_colon > 0:
        port_part = authority[last_colon + 1 :]
        if port_part == "" or _valid_port(port_part) is not None:
            end = last_colon
    if end <= 0 or authority[end - 1] != "]":
        return None
    open_index = authority.rfind("[", 0, end)
    if open_index < 0:
        return None
    content = authority[open_index + 1 : end - 1]
    if not content or not _valid_bracket_ipv6(content):
        return None
    return open_index


def _candidate_host_starts(authority: str, *, allow_single_label: bool = False) -> list[int]:
    starts: set[int] = set()
    host_parts = [authority]
    last_colon = authority.rfind(":")
    if last_colon > 0:
        port_part = authority[last_colon + 1 :]
        if port_part == "" or _valid_port(port_part) is not None:
            host_parts.insert(0, authority[:last_colon])
    bracket_start = _bracket_host_start(authority)
    if bracket_start is not None:
        starts.add(bracket_start)
    for host_part in host_parts:
        candidate_parts = [(0, host_part)]
        if "@" in host_part:
            at_index = host_part.rfind("@")
            candidate_parts.append((at_index + 1, host_part[at_index + 1 :]))
        for base_offset, candidate_part in candidate_parts:
            normalized_part = _normalize_domain_dots(candidate_part)
            ipv4 = IPV4_SUFFIX_RE.search(normalized_part)
            if ipv4 is not None:
                starts.add(base_offset + ipv4.start())
            domain_start = _valid_domain_suffix_start(
                normalized_part, allow_single_label=allow_single_label
            )
            if domain_start is not None:
                starts.add(base_offset + domain_start)
    if ":" in authority:
        for match in RAW_IPV6_HOST_RE.finditer(authority):
            starts.add(match.start())
    return sorted(starts)


def _schemeless_boundary_ok(token: str, start: int) -> bool:
    index = start
    while index > 0 and token[index - 1] in "_-":
        index -= 1
    if index == 0:
        return True
    previous = token[index - 1]
    return not (previous.isalnum() or previous in "._")


def _is_hex_digit(char: str) -> bool:
    return char in "0123456789abcdefABCDEF"


def _is_invisible(char: str) -> bool:
    code = ord(char)
    return (
        unicodedata.category(char) == "Cf"
        or 0xFE00 <= code <= 0xFE0F
        or 0xE0100 <= code <= 0xE01EF
        or char == "\u034f"
    )


def _normalize_char(char: str) -> str:
    if _is_invisible(char):
        return ""
    normalized = unicodedata.normalize("NFKC", char)
    normalized = (
        normalized.replace("\u3002", ".")
        .replace("\uff0e", ".")
        .replace("\uff61", ".")
        .replace("\u2024", ".")
        .replace("\ufe52", ".")
    )
    return "".join(ch for ch in normalized if not _is_invisible(ch))


def _decode_percent_bytes(data: bytes) -> list[tuple[str, int]]:
    decoded: list[tuple[str, int]] = []
    index = 0
    length = len(data)
    while index < length:
        byte = data[index]
        if byte < 0x80:
            decoded.append((chr(byte), index))
            index += 1
            continue
        size = 0
        if 0xC2 <= byte <= 0xDF:
            size = 2
        elif 0xE0 <= byte <= 0xEF:
            size = 3
        elif 0xF0 <= byte <= 0xF4:
            size = 4
        if size and index + size <= length:
            try:
                text = bytes(data[index : index + size]).decode("utf-8")
            except UnicodeDecodeError:
                text = ""
            if text:
                decoded.append((text, index))
                index += size
                continue
        index += 1
    return decoded


def _normalize_token_with_map(token: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    mapping: list[int] = []
    index = 0
    length = len(token)
    while index < length:
        char = token[index]
        if (
            char == "%"
            and index + 2 < length
            and _is_hex_digit(token[index + 1])
            and _is_hex_digit(token[index + 2])
        ):
            start = index
            cursor = index
            data = bytearray()
            while (
                cursor + 2 < length
                and token[cursor] == "%"
                and _is_hex_digit(token[cursor + 1])
                and _is_hex_digit(token[cursor + 2])
            ):
                data.append(int(token[cursor + 1 : cursor + 3], 16))
                cursor += 3
            for decoded_char, byte_offset in _decode_percent_bytes(bytes(data)):
                for normalized_char in _normalize_char(decoded_char):
                    chars.append(normalized_char)
                    mapping.append(start + 3 * byte_offset)
            index = cursor
            continue
        for normalized_char in _normalize_char(char):
            chars.append(normalized_char)
            mapping.append(index)
        index += 1
    return "".join(chars), mapping


def _normalize_structural_with_map(token: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    mapping: list[int] = []
    index = 0
    while index < len(token):
        entity = HTML_ENTITY_RE.match(token, index)
        if entity is not None:
            decoded = html.unescape(entity.group(0))
            for decoded_char in decoded:
                for normalized_char in _normalize_char(decoded_char):
                    chars.append(normalized_char)
                    mapping.append(index)
            index = entity.end()
            continue
        for normalized_char in _normalize_char(token[index]):
            chars.append(normalized_char)
            mapping.append(index)
        index += 1
    return "".join(chars), mapping


def _parse_protocol_authority(authority: str) -> bool:
    userinfo, separator, hostport = authority.rpartition("@")
    if separator and not hostport:
        return False
    if not separator:
        hostport = authority
    decoded_hostport = _normalize_token_with_map(hostport)[0]
    if not decoded_hostport:
        return False
    return _split_schemeless_url(decoded_hostport + "/", allow_single_label=True) is not None


def _strip_trailing_group(value: str) -> str:
    if not value:
        return value
    close_char = value[-1]
    if close_char == ")":
        open_char = "("
    elif close_char == "]":
        open_char = "["
    else:
        return value
    depth = 0
    for index in range(len(value) - 1, -1, -1):
        char = value[index]
        if char == close_char:
            depth += 1
        elif char == open_char:
            depth -= 1
            if depth == 0:
                return value[:index]
    return value


def _valid_protocol_authority(authority: str) -> bool:
    wrapper_chars = ".,;:!?)}»'\"\u201d\u2019*_~`|]"
    seen: set[str] = set()
    queue = [authority]
    candidates: list[str] = []
    while queue and len(seen) < 32:
        value = queue.pop(0)
        if not value or value in seen:
            continue
        seen.add(value)
        candidates.append(value)
        if _parse_protocol_authority(value):
            return True
        group = _strip_trailing_group(value)
        if group and group != value:
            queue.append(group)
        last = value[-1]
        if last in wrapper_chars and not (last == "]" and value.count("[") >= value.count("]")):
            queue.append(value[:-1])
    return False


def _protocol_relative_spans(
    original_token: str, token_start: int, token_end: int
) -> list[tuple[int, int]]:
    structured, mapping = _normalize_structural_with_map(original_token)
    if "//" not in structured:
        return []
    bracket_depths: list[int] = []
    paren_depths: list[int] = []
    single_quotes: list[bool] = []
    double_quotes: list[bool] = []
    bracket_depth = 0
    paren_depth = 0
    in_single = False
    in_double = False
    for char in structured:
        bracket_depths.append(bracket_depth)
        paren_depths.append(paren_depth)
        single_quotes.append(in_single)
        double_quotes.append(in_double)
        if char == "[":
            bracket_depth += 1
        elif char == "]" and bracket_depth > 0:
            bracket_depth -= 1
        elif char == "(":
            paren_depth += 1
        elif char == ")" and paren_depth > 0:
            paren_depth -= 1
        if char == "'":
            in_single = not in_single
        elif char == '"':
            in_double = not in_double
    length = len(structured)
    next_hard = [length] * (length + 1)
    nearest_hard = length
    for index in range(length - 1, -1, -1):
        if structured[index] in "/?#<>":
            nearest_hard = index
        next_hard[index] = nearest_hard
    last_at_before = [-1] * (length + 1)
    last_at = -1
    for index, char in enumerate(structured):
        last_at_before[index] = last_at
        if char == "@":
            last_at = index
    last_at_before[length] = last_at
    search_from = 0
    while True:
        found = structured.find("//", search_from)
        if found < 0:
            return []
        if found > 0:
            previous = structured[found - 1]
            if previous.isalnum():
                search_from = found + 1
                continue
        if "@" in structured[found + 2 :]:
            start_original = mapping[found] if found < len(mapping) else 0
            return [(token_start + start_original, token_end)]
        prefix_bracket_depth = bracket_depths[found]
        prefix_paren_depth = paren_depths[found]
        region_start = found + 2
        region_end = next_hard[region_start] if region_start < length else length
        at_index = last_at_before[region_end]
        if at_index >= region_start:
            hostport_end = at_index + 1
            current_bracket_depth = prefix_bracket_depth
            current_paren_depth = prefix_paren_depth
            while hostport_end < length:
                char = structured[hostport_end]
                if char in "/?#<>\"'":
                    break
                if char == "&" and any(
                    structured.startswith(entity, hostport_end) for entity in PROTOCOL_ENTITIES
                ):
                    break
                if (
                    prefix_bracket_depth > 0
                    and char == "]"
                    and current_bracket_depth == prefix_bracket_depth
                ):
                    break
                if (
                    prefix_paren_depth > 0
                    and char == ")"
                    and current_paren_depth == prefix_paren_depth
                ):
                    break
                if char == "[":
                    current_bracket_depth += 1
                elif char == "]" and current_bracket_depth > 0:
                    current_bracket_depth -= 1
                if char == "(":
                    current_paren_depth += 1
                elif char == ")" and current_paren_depth > 0:
                    current_paren_depth -= 1
                hostport_end += 1
            candidate = structured[found + 2 : hostport_end]
            if candidate and _parse_protocol_authority(candidate):
                start_original = mapping[found] if found < len(mapping) else 0
                return [(token_start + start_original, token_end)]
        current_bracket_depth = prefix_bracket_depth
        current_paren_depth = prefix_paren_depth
        authority_end = found + 2
        while authority_end < len(structured):
            char = structured[authority_end]
            if (
                prefix_bracket_depth > 0
                and char == "]"
                and current_bracket_depth == prefix_bracket_depth
            ):
                break
            if prefix_paren_depth > 0 and char == ")" and current_paren_depth == prefix_paren_depth:
                in_userinfo = False
                for upcoming in structured[authority_end + 1 :]:
                    if upcoming == "@":
                        in_userinfo = True
                        break
                    if upcoming in "/?#":
                        break
                if not in_userinfo:
                    break
            if char in "/?#<>":
                break
            if char in "\"'" and (
                (char == "'" and single_quotes[found]) or (char == '"' and double_quotes[found])
            ):
                break
            if char == "&" and any(
                structured.startswith(entity, authority_end) for entity in PROTOCOL_ENTITIES
            ):
                break
            if char == "[":
                current_bracket_depth += 1
            elif char == "]" and current_bracket_depth > 0:
                current_bracket_depth -= 1
            if char == "(":
                current_paren_depth += 1
            elif char == ")" and current_paren_depth > 0:
                current_paren_depth -= 1
            authority_end += 1
        authority = structured[found + 2 : authority_end]
        if authority and _valid_protocol_authority(authority):
            start_original = mapping[found] if found < len(mapping) else 0
            return [(token_start + start_original, token_end)]
        search_from = found + 1


def _schemeless_contact_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for token_match in re.finditer(r"\S+", text):
        original_token = token_match.group(0)
        token_start = token_match.start()
        token_end = token_match.end()
        protocol_spans = _protocol_relative_spans(original_token, token_start, token_end)
        if protocol_spans:
            spans.extend(protocol_spans)
        token, origin = _normalize_token_with_map(original_token)
        segment_start = 0
        stop_token = False
        for sep_index, char in enumerate(token):
            if char not in "/?#":
                continue
            authority = token[segment_start:sep_index]
            if authority:
                allow_single_label = (
                    segment_start >= 2 and token[segment_start - 2 : segment_start] == "//"
                )
                for host_rel in _candidate_host_starts(
                    authority, allow_single_label=allow_single_label
                ):
                    host_abs = segment_start + host_rel
                    if host_abs >= len(origin):
                        continue
                    if not _schemeless_boundary_ok(token, host_abs):
                        continue
                    matched, trim = _schemeless_candidate(
                        token[host_abs:], allow_single_label=allow_single_label
                    )
                    if not matched:
                        continue
                    if trim is None:
                        stop_token = True
                        break
                    span_start = host_abs + trim
                    if "@" in authority:
                        span_start = segment_start
                    start_index = min(span_start, len(origin) - 1)
                    spans.append((token_start + origin[start_index], token_end))
                    stop_token = True
                    break
            if stop_token:
                break
            segment_start = sep_index + 1
    return spans


OPEN_TO_CLOSE = {"(": ")", "[": "]", "{": "}"}
CLOSE_TO_OPEN = {close: open_ for open_, close in OPEN_TO_CLOSE.items()}


def _clean_tech_path(path: str) -> str:
    value = path.rstrip(".,;:!?'\"")
    matches = [-2] * len(value)
    stack: list[tuple[int, str]] = []
    for index, char in enumerate(value):
        if char in OPEN_TO_CLOSE:
            stack.append((index, char))
        elif char in CLOSE_TO_OPEN:
            if stack and stack[-1][1] == CLOSE_TO_OPEN[char]:
                open_index, _ = stack.pop()
                matches[open_index] = index
                matches[index] = open_index
            else:
                matches[index] = -1
    start = 0
    end = len(value)
    while start < end and value[start] in OPEN_TO_CLOSE and matches[start] == end - 1:
        start += 1
        end -= 1
    while end > start and value[end - 1] in CLOSE_TO_OPEN and matches[end - 1] == -1:
        end -= 1
    return value[start:end].rstrip(".,;:!?'\"")


DATE_FRAGMENT_RE = re.compile(
    r"^(?:"
    r"(?:0?[1-9]|1[0-2])[.\-/](?:0?[1-9]|[12]\d|3[01])|"
    r"(?:0?[1-9]|[12]\d|3[01])[.\-/](?:0?[1-9]|1[0-2])|"
    r"(?:19|20)\d{2}[.\-/](?:0?[1-9]|1[0-2])[.\-/](?:0?[1-9]|[12]\d|3[01])"
    r")$"
)


def _composite_is_version_or_date(text: str) -> bool:
    tokens = re.findall(r"\d+(?:[.\-/]\d+)*", text)
    if not tokens:
        return True
    years = [token for token in tokens if re.fullmatch(r"(?:19|20)\d{2}", token)]
    versions = [
        token
        for token in tokens
        if re.fullmatch(r"(?:\d\.\d+(?:\.\d+)*|\d{1,2}\.\d+\.\d+(?:\.\d+)*)", token)
    ]
    date_fragments = [token for token in tokens if DATE_FRAGMENT_RE.fullmatch(token)]
    if versions and years:
        return True
    return bool(
        tokens
        and all(token in date_fragments or token in years for token in tokens)
        and (date_fragments or years)
    )


def _phone_scan_text(
    text: str,
    spans: list[tuple[int, int]],
) -> tuple[str, list[int], list[int], list[int]]:
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    placeholders: list[int] = []
    index = 0
    span_index = 0
    previous_space = False
    while index < len(text):
        if span_index < len(spans) and index == spans[span_index][0]:
            start, end = spans[span_index]
            chars.append(" ")
            starts.append(start)
            ends.append(end)
            placeholders.append(len(chars) - 1)
            previous_space = True
            index = end
            span_index += 1
            continue
        char = text[index]
        if char in " \t\r\f\v":
            if not previous_space:
                chars.append(" ")
                starts.append(index)
                ends.append(index + 1)
                previous_space = True
        elif char == "\n":
            chars.append(char)
            starts.append(index)
            ends.append(index + 1)
            previous_space = False
        else:
            chars.append(char)
            starts.append(index)
            ends.append(index + 1)
            previous_space = False
        index += 1
    return "".join(chars), starts, ends, placeholders


def contact_spans(text: str) -> list[tuple[int, int, bool]]:
    base_intervals: list[tuple[int, int]] = []
    for pattern in (CONTACT_URL_RE, URL_RE, EMAIL_RE, HANDLE_RE):
        base_intervals.extend((match.start(), match.end()) for match in pattern.finditer(text))
    base_intervals.extend(_schemeless_contact_spans(text))
    base_spans = _merge_intervals(base_intervals)
    spans: list[tuple[int, int, bool]] = [(start, end, False) for start, end in base_spans]
    scan_text, starts, ends, placeholders = _phone_scan_text(text, base_spans)
    segments: list[tuple[int, int]] = []
    segment_start = 0
    for placeholder in placeholders:
        segments.append((segment_start, placeholder))
        segment_start = placeholder + 1
    segments.append((segment_start, len(scan_text)))

    def has_phone_context(position: int) -> bool:
        prefix = scan_text[max(0, position - 80) : position]
        return PHONE_CONTEXT_RE.search(prefix) is not None

    for seg_start, seg_end in segments:
        for match in PHONE_RE.finditer(scan_text, seg_start, seg_end):
            start, end = match.start(), match.end()
            digits = _digit_count(match.group(0))
            original_start = starts[start]
            original_end = ends[end - 1]
            if digits >= 10:
                spans.append((original_start, original_end, False))
            elif digits >= SHORT_PHONE_FLOOR and has_phone_context(start):
                spans.append((original_start, original_end, True))
    if placeholders:
        placeholder_index = 0
        for match in PHONE_RE.finditer(scan_text):
            start, end = match.start(), match.end()
            while placeholder_index < len(placeholders) and placeholders[placeholder_index] < start:
                placeholder_index += 1
            crosses_contact = (
                placeholder_index < len(placeholders) and placeholders[placeholder_index] < end
            )
            if not crosses_contact:
                continue
            digits = _digit_count(match.group(0))
            if digits < SHORT_PHONE_FLOOR or not has_phone_context(start):
                continue
            if digits < 10 and _composite_is_version_or_date(match.group(0)):
                continue
            spans.append((starts[start], ends[end - 1], True))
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
