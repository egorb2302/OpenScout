import json
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from scout.contacts import contact_spans, trim_quote_contacts
from scout.limits import ensure_text_clean
from scout.skills import SKILL_BY_ID, match_skills

MAX_EXTRACTION_MENTIONS = 500
MAX_EVIDENCE_QUOTE_CHARS = 1000
MAX_EXPRESSION_DEPTH = 32
MAX_ATTRIBUTE_CHARS = 200
MAX_SKILL_LABEL_CHARS = 100
MAX_SALARY_AMOUNT = 1_000_000_000_000
LEVEL_STRENGTH = {"basic": 1, "working": 2, "strong": 3, "unspecified": 0}
PRIORITY_STRENGTH = {"required": 3, "preferred": 2, "ambiguous": 1}

AttributeSource = Literal["text", "title", "metadata", "missing"]
WorkMode = Literal["remote", "hybrid", "onsite", "unspecified"]
Language = Literal["en", "ru", "unspecified"]
Priority = Literal["required", "preferred", "ambiguous"]
Level = Literal["basic", "working", "strong", "unspecified"]

WORK_MODE_VALUES: dict[str, WorkMode] = {
    "remote": "remote",
    "удалённо": "remote",
    "удаленно": "remote",
    "hybrid": "hybrid",
    "гибрид": "hybrid",
    "onsite": "onsite",
    "on-site": "onsite",
    "office": "onsite",
    "офис": "onsite",
    "unspecified": "unspecified",
    "not specified": "unspecified",
    "не указано": "unspecified",
}
LANGUAGE_VALUES: dict[str, Language] = {"en": "en", "ru": "ru", "unspecified": "unspecified"}
CURRENCY_SYMBOLS: dict[str, str] = {"$": "USD", "€": "EUR", "£": "GBP", "₽": "RUB"}

REQUIRED_HEADINGS = (
    "requirements (required)",
    "required",
    "must have",
    "must-have",
    "requirements required",
    "требования (обязательно)",
    "обязательно",
    "обязательные требования",
)
PREFERRED_HEADINGS = (
    "nice to have (preferred)",
    "nice to have",
    "preferred",
    "preferred qualifications",
    "желательно",
    "будет плюсом",
    "предпочтительно",
)
AMBIGUOUS_HEADINGS = (
    "requirements",
    "требования",
    "skills",
    "навыки",
    "qualifications",
    "квалификация",
)
STOP_HEADINGS = (
    "responsibilities",
    "задачи",
    "work mode",
    "формат работы",
    "posted",
    "дата публикации",
    "about",
    "summary",
    "benefits",
    "условия",
    "о компании",
    "описание",
    "english editing",
    "what i built",
    "what is inside",
    "my role",
    "status",
    "experience",
)
HEADING_MAX_CHARS = 100
FIRST_LINE_LIMIT = 320
NEGATED_REQUIRED_RE = re.compile(
    r"(?<![\w])(?:not|no)\s+(?:strictly\s+)?required(?![\w])|не\s+обязательн",
    re.IGNORECASE,
)
LOCAL_PRIORITY_OVERRIDE_RE = re.compile(
    r"(?<![\w])(?:not|no)\s+(?:strictly\s+)?(?:required|mandatory|necessary)(?![\w])|"
    r"(?<![\w])(?:optional|preferred)(?![\w])|"
    r"не\s+обязательн|необязательн|по\s+желанию|желательн",
    re.IGNORECASE,
)
BULLET_PREFIX_RE = re.compile(r"^(?:[-*•]\s+|\d+[.)]\s+)")
MARKDOWN_HEADING_RE = re.compile(r"^#{1,6}\s+")
OR_RE = re.compile(r"(?<![\w])(or|или)(?![\w])", re.IGNORECASE | re.UNICODE)
AND_RE = re.compile(r"(?<![\w])(and|и)(?![\w])", re.IGNORECASE | re.UNICODE)
EITHER_RE = re.compile(r"(?<![\w])either(?![\w])", re.IGNORECASE | re.UNICODE)
EN_WORK_RE = re.compile(
    r"\bwork mode\s*:\s*(remote|hybrid|onsite|on-site|office|unspecified|not specified)\b",
    re.IGNORECASE,
)
RU_WORK_RE = re.compile(
    r"Формат работы\s*:\s*(удал[её]нно|гибрид|офис|не указано)",
    re.IGNORECASE,
)
POSTED_RE = re.compile(
    r"(?:Posted|Дата публикации)\s*:\s*(\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
EN_ROLE_RE = re.compile(
    r"^(?P<employer>[^\n]{1,120}?)\s+"
    r"(?:is hiring|is seeking|is looking for|needs|seeks|is recruiting)\s+"
    r"(?:(?:an?|the)\s+)?(?P<role>[^\n]{1,120}?)(?=\s+(?:for|to|in|at)\b|[.,!?]|$)",
    re.IGNORECASE,
)
RU_COMPANY_RE = re.compile(
    r"^Компания\s+(?P<employer>[^\n]{1,120}?)\s+ищет\s+"
    r"(?P<role>[^\n]{1,120}?)(?=\s+(?:в|для)\b|[.,!?]|$)",
    re.IGNORECASE,
)
RU_ROLE_RE = re.compile(
    r"^(?P<employer>[А-ЯЁA-Z][^\n]{1,120}?)\s+(?:ищет|приглашает)\s+"
    r"(?P<role>[^\n]{1,120}?)(?=\s+(?:в|для)\b|[.,!?]|$)",
    re.IGNORECASE,
)
SALARY_NUMBER_RE = re.compile(
    r"(?P<currency>USD|EUR|GBP|RUB|\$|€|£|₽)?\s*"
    r"(?P<min>\d{1,3}(?:[ ,]\d{3})+|\d{1,12})(?:\.(?P<min_frac>\d+))?(?P<min_k>[kK])?"
    r"(?:\s*(?:-|–|—|to|до)\s*"
    r"(?P<currency_range>USD|EUR|GBP|RUB|\$|€|£|₽)?\s*"
    r"(?P<max>\d{1,3}(?:[ ,]\d{3})+|\d{1,12})(?:\.(?P<max_frac>\d+))?"
    r"(?P<max_k>[kK])?)?"
    r"(?:\s*(?P<currency2>USD|EUR|GBP|RUB|\$|€|£|₽)(?!\s*\d))?",
    re.UNICODE,
)
LEVEL_STRONG = ("strong", "solid", "deep", "expert", "уверенн", "глубок", "сильн")
LEVEL_WORKING = (
    "working knowledge",
    "experience",
    "production",
    "hands-on",
    "commercial",
    "опыт",
    "коммерческ",
    "практик",
)
LEVEL_BASIC = ("basic", "basics", "fundamental", "базов")


class ExtractionLimitError(ValueError):
    pass


class ExtractionValidationError(ValueError):
    pass


class ExpressionDepthError(ExtractionValidationError):
    pass


def _clean_optional(value: str | None, max_len: int) -> str | None:
    if value is None:
        return None
    ensure_text_clean(value)
    stripped = " ".join(value.split())
    if not stripped or len(stripped) > max_len:
        return None
    return stripped


class SalaryRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_min: int | None = Field(default=None, ge=0, le=MAX_SALARY_AMOUNT)
    amount_max: int | None = Field(default=None, ge=0, le=MAX_SALARY_AMOUNT)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")

    @model_validator(mode="after")
    def validate_range(self) -> "SalaryRange":
        if self.amount_min is None and self.amount_max is None and self.currency is None:
            raise ValueError("At least one salary field is required")
        if (
            self.amount_min is not None
            and self.amount_max is not None
            and self.amount_min > self.amount_max
        ):
            raise ValueError("Salary minimum is greater than maximum")
        return self


class EvidenceSpan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)
    match_char_start: int = Field(ge=0)
    match_char_end: int = Field(gt=0)
    quote: str = Field(min_length=1, max_length=MAX_EVIDENCE_QUOTE_CHARS)

    @field_validator("quote")
    @classmethod
    def validate_quote(cls, value: str) -> str:
        ensure_text_clean(value)
        if not value or value.strip() == "":
            raise ValueError("Evidence quote must not be blank")
        return value

    @model_validator(mode="after")
    def validate_span(self) -> "EvidenceSpan":
        if self.char_end <= self.char_start:
            raise ValueError("Evidence span is empty")
        if self.char_end - self.char_start != len(self.quote):
            raise ValueError("Evidence quote length does not match offsets")
        if self.char_end - self.char_start > MAX_EVIDENCE_QUOTE_CHARS:
            raise ValueError("Evidence quote is too long")
        if not (self.char_start <= self.match_char_start < self.match_char_end <= self.char_end):
            raise ValueError("Match offsets are outside the evidence span")
        return self


class RequirementMention(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: str
    skill_label: str = Field(min_length=1, max_length=MAX_SKILL_LABEL_CHARS)
    priority: Priority
    level: Level = "unspecified"
    group_id: UUID | None = None
    alternative_index: int | None = Field(default=None, ge=0)
    review_required: bool = False
    evidence: EvidenceSpan

    @field_validator("skill_id")
    @classmethod
    def validate_skill(cls, value: str) -> str:
        if value not in SKILL_BY_ID:
            raise ValueError("Unknown skill id")
        return value

    @field_validator("skill_label")
    @classmethod
    def validate_label(cls, value: str) -> str:
        ensure_text_clean(value)
        stripped = value.strip()
        if not stripped or len(stripped) > MAX_SKILL_LABEL_CHARS:
            raise ValueError("Invalid skill label")
        return stripped

    @model_validator(mode="after")
    def validate_group(self) -> "RequirementMention":
        if (self.group_id is None) != (self.alternative_index is None):
            raise ValueError("Alternative group and index must be paired")
        return self


class VacancyExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str | None = Field(default=None, max_length=MAX_ATTRIBUTE_CHARS)
    employer: str | None = Field(default=None, max_length=MAX_ATTRIBUTE_CHARS)
    work_mode: WorkMode = "unspecified"
    language: Language = "unspecified"
    posted_at: date | None = None
    salary: SalaryRange | None = None
    role_source: AttributeSource = "missing"
    employer_source: AttributeSource = "missing"
    work_mode_source: AttributeSource = "missing"
    language_source: AttributeSource = "missing"
    posted_at_source: AttributeSource = "missing"
    salary_source: AttributeSource = "missing"
    requirements: list[RequirementMention] = Field(
        default_factory=list, max_length=MAX_EXTRACTION_MENTIONS
    )

    @field_validator("role", "employer")
    @classmethod
    def validate_attribute(cls, value: str | None) -> str | None:
        cleaned = _clean_optional(value, MAX_ATTRIBUTE_CHARS)
        if value is not None and cleaned is None:
            raise ValueError("Attribute is blank or too long")
        return cleaned


@dataclass(slots=True)
class TextFacts:
    role: str | None = None
    employer: str | None = None
    work_mode: WorkMode | None = None
    language: Language | None = None
    posted_at: date | None = None
    salary: SalaryRange | None = None
    mentions: list[dict[str, Any]] = field(default_factory=list)
    requirement_lines_total: int = 0
    requirement_lines_recognized: int = 0


@dataclass(frozen=True, slots=True)
class ExtractionDraftRequest:
    facts: TextFacts
    title: str
    metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ExtractionOutcome:
    extraction: VacancyExtraction
    requirement_lines_total: int
    requirement_lines_recognized: int


def _iter_lines(text: str) -> list[tuple[int, int, str]]:
    lines: list[tuple[int, int, str]] = []
    offset = 0
    for raw in text.splitlines(keepends=True):
        content = raw.rstrip("\r\n")
        start = offset
        end = start + len(content)
        lines.append((start, end, content))
        offset += len(raw)
    return lines


def _normalize_heading(line: str) -> str:
    stripped = line.strip()
    stripped = MARKDOWN_HEADING_RE.sub("", stripped)
    return stripped.strip().rstrip(":").strip().lower()


def _heading_priority(line: str) -> Priority | Literal["stop", "none"]:
    normalized = _normalize_heading(line)
    if not normalized or len(normalized) > HEADING_MAX_CHARS:
        return "none"
    negated_required = NEGATED_REQUIRED_RE.search(normalized) is not None
    if normalized in REQUIRED_HEADINGS or (
        "required" in normalized and not negated_required and len(normalized) <= 60
    ):
        return "required"
    if normalized in PREFERRED_HEADINGS or (
        ("preferred" in normalized or "nice to have" in normalized) and len(normalized) <= 60
    ):
        return "preferred"
    if normalized in AMBIGUOUS_HEADINGS:
        return "ambiguous"
    if negated_required:
        return "stop"
    if normalized in STOP_HEADINGS or (
        normalized.startswith(STOP_HEADINGS) and len(normalized) <= 60
    ):
        return "stop"
    return "none"


def _extract_employer_role_text(text: str) -> tuple[str | None, str | None]:
    first = ""
    for line in text.splitlines():
        if line.strip():
            first = line.strip()[:FIRST_LINE_LIMIT]
            break
    if not first:
        return None, None
    for pattern in (RU_COMPANY_RE, RU_ROLE_RE, EN_ROLE_RE):
        match = pattern.search(first)
        if match:
            employer = _clean_optional(match.group("employer"), MAX_ATTRIBUTE_CHARS)
            role = _clean_optional(match.group("role"), MAX_ATTRIBUTE_CHARS)
            if employer and role:
                return employer, role
    return None, None


def _parse_title(title: str) -> tuple[str | None, str | None]:
    cleaned = _clean_optional(title, MAX_ATTRIBUTE_CHARS * 2)
    if not cleaned:
        return None, None
    for separator in (" — ", " – ", " - ", " | "):
        if separator in cleaned:
            first, second = cleaned.split(separator, 1)
            role = _clean_optional(first, MAX_ATTRIBUTE_CHARS)
            employer = _clean_optional(second, MAX_ATTRIBUTE_CHARS)
            return role, employer
    return _clean_optional(cleaned, MAX_ATTRIBUTE_CHARS), None


def _metadata_text(metadata: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, str):
            cleaned = _clean_optional(value, MAX_ATTRIBUTE_CHARS)
            if cleaned:
                return cleaned
    return None


def _metadata_work_mode(metadata: dict[str, Any]) -> WorkMode | None:
    value = metadata.get("work_mode")
    if isinstance(value, str) and value.strip():
        return WORK_MODE_VALUES.get(value.strip().lower())
    return None


def _metadata_language(metadata: dict[str, Any]) -> Language | None:
    value = metadata.get("language")
    if isinstance(value, str) and value.strip():
        return LANGUAGE_VALUES.get(value.strip().lower())
    return None


def _metadata_posted_at(metadata: dict[str, Any]) -> date | None:
    value = metadata.get("posted_at", metadata.get("date"))
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def _valid_int(value: Any) -> int | None:
    if type(value) is int and 0 <= value <= MAX_SALARY_AMOUNT:
        return value
    return None


def _metadata_salary(metadata: dict[str, Any]) -> SalaryRange | None:
    value = metadata.get("salary")
    if not isinstance(value, dict):
        return None
    amount_min = _valid_int(value.get("amount_min"))
    amount_max = _valid_int(value.get("amount_max"))
    currency = value.get("currency")
    currency_value: str | None = None
    if isinstance(currency, str) and re.fullmatch(r"[A-Za-z]{3}", currency.strip()):
        currency_value = currency.strip().upper()
    try:
        return SalaryRange(
            amount_min=amount_min,
            amount_max=amount_max,
            currency=currency_value,
        )
    except ValueError:
        return None


def _parse_text_salary(text: str) -> SalaryRange | None:
    for line in text.splitlines():
        lower = line.lower()
        if not any(
            marker in lower
            for marker in ("salary", "зарплат", "оклад", "оплат", "$", "€", "£", "₽")
        ):
            continue

        def parse_amount(
            number: str,
            fraction: str | None,
            explicit_k: bool,
            shared_k: bool,
        ) -> int | None:
            cleaned = re.sub(r"[ ,]", "", number)
            if fraction:
                cleaned = f"{cleaned}.{fraction}"
            try:
                value = Decimal(cleaned)
            except InvalidOperation:
                return None
            has_separator = "," in number or " " in number
            if explicit_k or (shared_k and not has_separator and value < 1000):
                value *= 1000
            if value != value.to_integral_value():
                return None
            amount = int(value)
            return amount if 0 <= amount <= MAX_SALARY_AMOUNT else None

        for match in SALARY_NUMBER_RE.finditer(line):
            resolved_currencies = {
                CURRENCY_SYMBOLS.get(raw, raw.upper() if raw.isalpha() else raw)
                for raw in (
                    match.group("currency"),
                    match.group("currency_range"),
                    match.group("currency2"),
                )
                if raw
            }
            if len(resolved_currencies) != 1:
                continue
            currency = next(iter(resolved_currencies))
            if currency not in {"USD", "EUR", "GBP", "RUB"}:
                continue
            min_k = match.group("min_k")
            max_k = match.group("max_k")
            shared_k = bool(min_k or max_k)
            amount_min = parse_amount(
                match.group("min"), match.group("min_frac"), bool(min_k), shared_k
            )
            if amount_min is None:
                continue
            amount_max = (
                parse_amount(match.group("max"), match.group("max_frac"), bool(max_k), shared_k)
                if match.group("max") is not None
                else None
            )
            if match.group("max") is not None and amount_max is None:
                continue
            try:
                return SalaryRange(
                    amount_min=amount_min,
                    amount_max=amount_max,
                    currency=currency,
                )
            except ValueError:
                continue
    return None


def _infer_language(text: str) -> Language:
    cyrillic = sum(1 for char in text if "А" <= char <= "я" or char in "Ёё")
    latin = sum(1 for char in text if ("A" <= char <= "Z") or ("a" <= char <= "z"))
    if cyrillic == 0 and latin == 0:
        return "unspecified"
    return "ru" if cyrillic > latin else "en"


def _extract_level(line: str) -> Level:
    lower = line.lower()
    if any(cue in lower for cue in LEVEL_STRONG):
        return "strong"
    if any(cue in lower for cue in LEVEL_WORKING):
        return "working"
    if any(cue in lower for cue in LEVEL_BASIC):
        return "basic"
    return "unspecified"


LEVEL_BOUNDARY_RE = re.compile(
    r"[;:,.!?\n]|(?<![\w])(?:and|or|but|и|или|но|а)(?![\w])",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _Atom:
    start: int
    end: int
    skill_id: str
    skill_label: str
    group_id: UUID | None = None
    alternative_index: int | None = None
    review_required: bool = False


ABBREVIATION_RE = re.compile(
    r"(?i)(?:^|[^A-Za-z])(?:e\.g|i\.e|etc|vs|mr|mrs|ms|dr|no|fig|approx)\.$"
)


def _priority_segments(line: str) -> list[tuple[int, int]]:
    segments: list[tuple[int, int]] = []
    start = 0
    depth = 0
    for index, char in enumerate(line):
        if char == "(":
            depth += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            continue
        if depth:
            continue
        boundary = char in ";\n"
        if char in ".!?":
            next_index = index + 1
            at_end_or_space = next_index >= len(line) or line[next_index].isspace()
            prefix = line[max(0, index - 16) : index + 1]
            is_abbreviation = char == "." and ABBREVIATION_RE.search(prefix) is not None
            boundary = at_end_or_space and not is_abbreviation
        if boundary:
            segments.append((start, index))
            start = index + 1
    segments.append((start, len(line)))
    return segments


def _local_priority_override(
    line: str,
    segments: list[tuple[int, int]],
    position: int,
) -> bool:
    for start, end in segments:
        if start <= position < end or (position == end and end == len(line)):
            return LOCAL_PRIORITY_OVERRIDE_RE.search(line[start:end]) is not None
    return LOCAL_PRIORITY_OVERRIDE_RE.search(line) is not None


def _level_segments(
    line: str,
    atoms: list[_Atom],
) -> tuple[list[tuple[int, int]], list[int]]:
    atom_starts = [atom.start for atom in atoms]
    segments: list[tuple[int, int]] = []
    start = 0
    for boundary in LEVEL_BOUNDARY_RE.finditer(line):
        index = bisect_right(atom_starts, boundary.start()) - 1
        inside_atom = (
            index >= 0
            and atoms[index].start < boundary.end()
            and boundary.start() < atoms[index].end
        )
        if not inside_atom and index + 1 < len(atoms):
            next_atom = atoms[index + 1]
            inside_atom = next_atom.start < boundary.end() and boundary.start() < next_atom.end
        if inside_atom:
            continue
        if boundary.start() > start:
            segments.append((start, boundary.start()))
        start = boundary.end()
    if start < len(line):
        segments.append((start, len(line)))
    if not segments:
        segments.append((0, len(line)))
    return segments, [item[0] for item in segments]


def _extract_mention_level(
    line: str,
    segments: list[tuple[int, int]],
    segment_starts: list[int],
    match_start: int,
) -> Level:
    index = max(0, bisect_right(segment_starts, match_start) - 1)
    start, end = segments[index]
    return _extract_level(line[start:end])


def _quote_span(
    line_content: str,
    line_start: int,
    match_start: int,
    match_end: int,
    spans: list[tuple[int, int, bool]] | None = None,
) -> tuple[int, int]:
    if len(line_content) <= MAX_EVIDENCE_QUOTE_CHARS:
        return line_start, line_start + len(line_content)
    local_start = max(0, match_start - 350)
    local_end = min(len(line_content), local_start + MAX_EVIDENCE_QUOTE_CHARS)
    if local_end - local_start < MAX_EVIDENCE_QUOTE_CHARS:
        local_start = max(0, local_end - MAX_EVIDENCE_QUOTE_CHARS)
    if match_end > local_end:
        local_end = min(len(line_content), match_end)
        local_start = max(0, local_end - MAX_EVIDENCE_QUOTE_CHARS)
    if match_start < local_start:
        local_start = match_start
        local_end = min(len(line_content), local_start + MAX_EVIDENCE_QUOTE_CHARS)
    local_start, local_end = trim_quote_contacts(
        line_content,
        local_start,
        local_end,
        match_start,
        match_end,
        MAX_EVIDENCE_QUOTE_CHARS,
        spans,
    )
    return line_start + local_start, line_start + local_end


@dataclass(slots=True)
class _Token:
    kind: str
    start: int
    end: int
    atom_index: int | None = None
    op: str | None = None


@dataclass(slots=True)
class _Node:
    kind: str
    atom: _Atom | None = None
    children: list["_Node"] = field(default_factory=list)


def _tokenize_expression(line: str, atoms: list[_Atom]) -> list[_Token]:
    tokens: list[_Token] = []
    boundaries = {end for _, end in _priority_segments(line)}
    occupied = [(atom.start, atom.end) for atom in atoms]
    open_implicit = 0
    atom_index = 0
    pos = 0
    while pos < len(line):
        while atom_index < len(atoms) and atoms[atom_index].start <= pos:
            atom = atoms[atom_index]
            if pos <= atom.start:
                tokens.append(
                    _Token(
                        kind="ATOM",
                        start=atom.start,
                        end=atom.end,
                        atom_index=atom_index,
                    )
                )
            pos = max(pos, atom.end)
            atom_index += 1
        if pos >= len(line):
            break
        if any(start <= pos < end for start, end in occupied):
            pos += 1
            continue
        char = line[pos]
        if char == "(":
            tokens.append(_Token(kind="LPAREN", start=pos, end=pos + 1))
            pos += 1
            continue
        if char == ")":
            tokens.append(_Token(kind="RPAREN", start=pos, end=pos + 1))
            pos += 1
            continue
        if char == ";" or pos in boundaries:
            for _ in range(open_implicit):
                tokens.append(_Token(kind="RPAREN", start=pos, end=pos))
            open_implicit = 0
            tokens.append(_Token(kind="SEMI", start=pos, end=pos + 1))
            pos += 1
            continue
        match_or = OR_RE.match(line, pos)
        if match_or is not None:
            tokens.append(_Token(kind="OP", start=pos, end=match_or.end(), op="OR"))
            pos = match_or.end()
            continue
        match_and = AND_RE.match(line, pos)
        if match_and is not None:
            if open_implicit > 0 and EITHER_RE.match(line[match_and.end() :].lstrip()):
                tokens.append(_Token(kind="RPAREN", start=pos, end=pos))
                open_implicit -= 1
            tokens.append(_Token(kind="OP", start=pos, end=match_and.end(), op="AND"))
            pos = match_and.end()
            continue
        match_either = EITHER_RE.match(line, pos)
        if match_either is not None:
            tokens.append(_Token(kind="LPAREN", start=pos, end=match_either.end()))
            open_implicit += 1
            pos = match_either.end()
            continue
        pos += 1
    for _ in range(open_implicit):
        tokens.append(_Token(kind="RPAREN", start=len(line), end=len(line)))
    return tokens


def _strip_edge_operators(tokens: list[_Token]) -> list[_Token]:
    result = list(tokens)
    while result and result[0].kind == "OP":
        result.pop(0)
    while result and result[-1].kind == "OP":
        result.pop()
    return result


def _remove_empty_parentheses(tokens: list[_Token]) -> list[_Token]:
    stack: list[tuple[int, bool]] = []
    intervals: list[tuple[int, int]] = []
    depth = 0
    for index, token in enumerate(tokens):
        if token.kind == "LPAREN":
            depth += 1
            if depth > MAX_EXPRESSION_DEPTH:
                raise ExpressionDepthError("Expression nesting is too deep")
            stack.append((index, False))
        elif token.kind == "RPAREN":
            if not stack:
                raise ExtractionValidationError("Unbalanced parentheses")
            open_index, has_atom = stack.pop()
            depth -= 1
            if has_atom:
                if stack:
                    parent_index, _ = stack[-1]
                    stack[-1] = (parent_index, True)
            else:
                intervals.append((open_index, index + 1))
        elif token.kind == "ATOM" and stack:
            open_index, _ = stack[-1]
            stack[-1] = (open_index, True)
    if stack:
        raise ExtractionValidationError("Unbalanced parentheses")
    if not intervals:
        return list(tokens)
    intervals.sort()
    merged: list[tuple[int, int]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    result: list[_Token] = []
    interval_index = 0
    for index, token in enumerate(tokens):
        while interval_index < len(merged) and index >= merged[interval_index][1]:
            interval_index += 1
        if (
            interval_index < len(merged)
            and merged[interval_index][0] <= index < merged[interval_index][1]
        ):
            continue
        result.append(token)
    return result


def _normalize_expression_tokens(tokens: list[_Token]) -> list[_Token]:
    stripped = _strip_edge_operators(tokens)
    cleaned = _remove_empty_parentheses(stripped)
    return _strip_edge_operators(cleaned)


def _balanced_parenthesis_pairs(tokens: list[_Token]) -> list[tuple[int, int]] | None:
    stack: list[int] = []
    pairs: list[tuple[int, int]] = []
    for index, token in enumerate(tokens):
        if token.kind == "LPAREN":
            stack.append(index)
        elif token.kind == "RPAREN":
            if not stack:
                return None
            pairs.append((stack.pop(), index))
    if stack:
        return None
    return pairs


def _parse_expression(tokens: list[_Token], atoms: list[_Atom]) -> _Node:
    normalized = _normalize_expression_tokens(tokens)
    if not normalized:
        raise ExtractionValidationError("Empty expression")
    position = 0
    depth = 0

    def peek() -> _Token | None:
        return normalized[position] if position < len(normalized) else None

    def parse_or() -> _Node:
        nonlocal position
        branches = [parse_and()]
        while True:
            token = peek()
            if token is not None and token.kind == "OP" and token.op == "OR":
                position += 1
                branches.append(parse_and())
            else:
                break
        if len(branches) == 1:
            return branches[0]
        return _Node(kind="OR", children=branches)

    def parse_and() -> _Node:
        nonlocal position
        children = [parse_primary()]
        while True:
            token = peek()
            if token is None:
                break
            if token.kind == "OP" and token.op == "AND":
                position += 1
                children.append(parse_primary())
            elif token.kind in {"ATOM", "LPAREN"}:
                children.append(parse_primary())
            else:
                break
        if len(children) == 1:
            return children[0]
        return _Node(kind="AND", children=children)

    def parse_primary() -> _Node:
        nonlocal position, depth
        token = peek()
        if token is None:
            raise ExtractionValidationError("Missing operand")
        if token.kind == "ATOM":
            if token.atom_index is None:
                raise ExtractionValidationError("Invalid atom")
            position += 1
            return _Node(kind="ATOM", atom=atoms[token.atom_index])
        if token.kind == "LPAREN":
            depth += 1
            if depth > MAX_EXPRESSION_DEPTH:
                raise ExpressionDepthError("Expression nesting is too deep")
            position += 1
            try:
                node = parse_or()
            finally:
                depth -= 1
            closing = peek()
            if closing is None or closing.kind != "RPAREN":
                raise ExtractionValidationError("Unclosed parentheses")
            position += 1
            return node
        raise ExtractionValidationError("Unexpected token")

    root = parse_or()
    if position != len(normalized):
        raise ExtractionValidationError("Unexpected trailing tokens")
    return root


def _build_mentions(
    line_content: str,
    line_start: int,
    remaining_mentions: int,
) -> list[dict[str, Any]]:
    raw_matches = match_skills(
        line_content,
        limit=remaining_mentions + 1,
        exclude_spans=[(start, end) for start, end, _ in contact_spans(line_content)],
    )
    if len(raw_matches) > remaining_mentions:
        raise ExtractionLimitError("Too many requirement mentions")
    atoms = [
        _Atom(
            start=match.start,
            end=match.end,
            skill_id=match.skill_id,
            skill_label=match.skill_label,
        )
        for match in raw_matches
    ]
    if not atoms:
        return []
    _parse_and_mark_expression(line_content, atoms)
    segments, segment_starts = _level_segments(line_content, atoms)
    line_spans = (
        contact_spans(line_content) if len(line_content) > MAX_EVIDENCE_QUOTE_CHARS else None
    )
    mentions: list[dict[str, Any]] = []
    for atom in atoms:
        level = _extract_mention_level(line_content, segments, segment_starts, atom.start)
        quote_start, quote_end = _quote_span(
            line_content, line_start, atom.start, atom.end, line_spans
        )
        quote = line_content[quote_start - line_start : quote_end - line_start]
        mentions.append(
            {
                "skill_id": atom.skill_id,
                "skill_label": atom.skill_label,
                "level": level,
                "group_id": str(atom.group_id) if atom.group_id is not None else None,
                "alternative_index": atom.alternative_index,
                "review_required": atom.review_required,
                "evidence": {
                    "char_start": quote_start,
                    "char_end": quote_end,
                    "match_char_start": line_start + atom.start,
                    "match_char_end": line_start + atom.end,
                    "quote": quote,
                },
            }
        )
    return mentions


def _mark_atoms_review_required(
    atoms: list[_Atom],
    indices: set[int] | None = None,
) -> None:
    for index, atom in enumerate(atoms):
        if indices is None or index in indices:
            atom.review_required = True
            atom.group_id = None
            atom.alternative_index = None


def _parse_and_mark_expression(line: str, atoms: list[_Atom]) -> None:
    tokens = _tokenize_expression(line, atoms)
    segments: list[list[_Token]] = [[]]
    for token in tokens:
        if token.kind == "SEMI":
            if segments[-1]:
                segments.append([])
        else:
            segments[-1].append(token)
    for segment in segments:
        if segment:
            _parse_segment_and_mark(segment, atoms)


def _parse_segment_and_mark(tokens: list[_Token], atoms: list[_Atom]) -> None:
    segment_atoms = {
        token.atom_index
        for token in tokens
        if token.kind == "ATOM" and token.atom_index is not None
    }
    try:
        parsed = _parse_expression(tokens, atoms)
    except ExpressionDepthError:
        _mark_atoms_review_required(atoms, segment_atoms)
        return
    except ExtractionValidationError:
        try:
            normalized = _normalize_expression_tokens(tokens)
        except ExtractionValidationError:
            _mark_atoms_review_required(atoms, segment_atoms)
            return
        pairs = _balanced_parenthesis_pairs(normalized)
        if pairs is None:
            _mark_atoms_review_required(atoms, segment_atoms)
            return
        broken_intervals: list[tuple[int, int]] = []
        broken_indices: set[int] = set()
        for open_index, close_index in pairs:
            inner = normalized[open_index + 1 : close_index]
            try:
                _parse_expression(inner, atoms)
            except ExtractionValidationError:
                broken_intervals.append((open_index, close_index + 1))
                for token in inner:
                    if token.kind == "ATOM" and token.atom_index is not None:
                        broken_indices.add(token.atom_index)
        if not broken_intervals:
            _mark_atoms_review_required(atoms, segment_atoms)
            return
        _mark_atoms_review_required(atoms, broken_indices)
        removed: set[int] = set()
        for start, end in broken_intervals:
            removed.update(range(start, end))
        remaining = [token for index, token in enumerate(normalized) if index not in removed]
        try:
            normalized_remaining = _normalize_expression_tokens(remaining)
            if not normalized_remaining:
                return
            parsed = _parse_expression(normalized_remaining, atoms)
        except ExtractionValidationError:
            _mark_atoms_review_required(atoms, segment_atoms)
            return
        _mark_or_paths(parsed, [], atoms)
        return
    _mark_or_paths(parsed, [], atoms)


def _mark_or_paths(node: _Node, path: list[tuple[UUID, int]], atoms: list[_Atom]) -> None:
    if node.kind == "ATOM" and node.atom is not None:
        atom = node.atom
        if len(path) > 1:
            atom.review_required = True
            atom.group_id = None
            atom.alternative_index = None
        elif len(path) == 1:
            atom.group_id, atom.alternative_index = path[0]
        return
    if node.kind == "OR":
        group_id = uuid4()
        for index, child in enumerate(node.children):
            _mark_or_paths(child, [*path, (group_id, index)], atoms)
        return
    for child in node.children:
        _mark_or_paths(child, path, atoms)


def parse_vacancy_text(text: str) -> TextFacts:
    ensure_text_clean(text)
    employer, role = _extract_employer_role_text(text)
    work_mode_text: WorkMode | None = None
    work_match = EN_WORK_RE.search(text) or RU_WORK_RE.search(text)
    if work_match is not None:
        work_mode_text = WORK_MODE_VALUES.get(work_match.group(1).strip().lower())
    posted_match = POSTED_RE.search(text)
    posted_text: date | None = None
    if posted_match is not None:
        try:
            posted_text = date.fromisoformat(posted_match.group(1))
        except ValueError:
            posted_text = None
    facts = TextFacts(
        role=role,
        employer=employer,
        work_mode=work_mode_text,
        language=_infer_language(text),
        posted_at=posted_text,
        salary=_parse_text_salary(text),
    )
    current_priority: Priority | None = None
    mentions: list[dict[str, Any]] = []
    lines_total = 0
    recognized = 0
    for line_start, line_end, raw_line in _iter_lines(text):
        stripped = raw_line.strip()
        if not stripped:
            continue
        bullet_match = BULLET_PREFIX_RE.match(stripped)
        if bullet_match is None:
            heading = _heading_priority(stripped)
            if heading in {"stop", "none"}:
                current_priority = None
            elif heading in {"required", "preferred", "ambiguous"}:
                current_priority = heading
            continue
        if current_priority is None:
            continue
        lines_total += 1
        prefix = stripped[: bullet_match.end()]
        leading_space = len(raw_line) - len(raw_line.lstrip())
        content_start = line_start + leading_space + len(prefix)
        content_end = line_end
        while content_end > content_start and text[content_end - 1].isspace():
            content_end -= 1
        line_content = text[content_start:content_end]
        if not line_content:
            continue
        line_mentions = _build_mentions(
            line_content,
            content_start,
            MAX_EXTRACTION_MENTIONS - len(mentions),
        )
        if line_mentions:
            recognized += 1
            priority_segments = _priority_segments(line_content)
            for mention in line_mentions:
                mention["priority"] = current_priority
                mention_start = mention["evidence"]["match_char_start"] - content_start
                if _local_priority_override(line_content, priority_segments, mention_start):
                    mention["review_required"] = True
                    mention["group_id"] = None
                    mention["alternative_index"] = None
                mentions.append(mention)
        if len(mentions) > MAX_EXTRACTION_MENTIONS:
            raise ExtractionLimitError("Too many requirement mentions")
    facts.mentions = mentions
    facts.requirement_lines_total = lines_total
    facts.requirement_lines_recognized = recognized
    return facts


def _draft_payload(request: ExtractionDraftRequest) -> dict[str, Any]:
    facts = request.facts
    metadata = request.metadata if isinstance(request.metadata, dict) else {}
    title_role, title_employer = _parse_title(request.title)
    meta_role = _metadata_text(metadata, ("role", "position"))
    meta_employer = _metadata_text(metadata, ("employer", "company"))

    role = facts.role
    role_source: AttributeSource = "text" if role else "missing"
    if role is None and title_role is not None:
        role = title_role
        role_source = "title"
    if role is None and meta_role is not None:
        role = meta_role
        role_source = "metadata"

    employer = facts.employer
    employer_source: AttributeSource = "text" if employer else "missing"
    if employer is None and title_employer is not None:
        employer = title_employer
        employer_source = "title"
    if employer is None and meta_employer is not None:
        employer = meta_employer
        employer_source = "metadata"

    work_mode: WorkMode = facts.work_mode or "unspecified"
    work_mode_source: AttributeSource = "text" if facts.work_mode is not None else "missing"
    if facts.work_mode is None:
        meta_work = _metadata_work_mode(metadata)
        if meta_work is not None:
            work_mode = meta_work
            work_mode_source = "metadata"

    language: Language = facts.language or "unspecified"
    language_source: AttributeSource = "text" if facts.language != "unspecified" else "missing"
    if facts.language in {None, "unspecified"}:
        meta_lang = _metadata_language(metadata)
        if meta_lang is not None and meta_lang != "unspecified":
            language = meta_lang
            language_source = "metadata"

    posted_at = facts.posted_at
    posted_source: AttributeSource = "text" if posted_at is not None else "missing"
    if posted_at is None:
        meta_posted = _metadata_posted_at(metadata)
        if meta_posted is not None:
            posted_at = meta_posted
            posted_source = "metadata"

    salary = facts.salary.model_dump() if facts.salary is not None else None
    salary_source: AttributeSource = "text" if salary is not None else "missing"
    if salary is None:
        meta_salary = _metadata_salary(metadata)
        if meta_salary is not None:
            salary = meta_salary.model_dump()
            salary_source = "metadata"

    return {
        "role": role,
        "employer": employer,
        "work_mode": work_mode,
        "language": language,
        "posted_at": posted_at.isoformat() if posted_at is not None else None,
        "salary": salary,
        "role_source": role_source,
        "employer_source": employer_source,
        "work_mode_source": work_mode_source,
        "language_source": language_source,
        "posted_at_source": posted_source,
        "salary_source": salary_source,
        "requirements": [{**mention} for mention in facts.mentions],
    }


def _dump_draft_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


_OUTPUT_PARSER: PydanticOutputParser[VacancyExtraction] = PydanticOutputParser(
    pydantic_object=VacancyExtraction
)
EXTRACTION_CHAIN = (
    RunnableLambda(_draft_payload) | RunnableLambda(_dump_draft_json) | _OUTPUT_PARSER
)


def verify_extraction_evidence(extraction: VacancyExtraction, text: str) -> None:
    if len(extraction.requirements) > MAX_EXTRACTION_MENTIONS:
        raise ExtractionLimitError("Too many requirements")
    for mention in extraction.requirements:
        evidence = mention.evidence
        if evidence.char_end > len(text) or evidence.char_start < 0:
            raise ExtractionValidationError("Evidence outside source")
        if text[evidence.char_start : evidence.char_end] != evidence.quote:
            raise ExtractionValidationError("Evidence quote is not exact")
        if mention.skill_id not in SKILL_BY_ID:
            raise ExtractionValidationError("Unknown skill")
        if not (
            evidence.char_start
            <= evidence.match_char_start
            < evidence.match_char_end
            <= evidence.char_end
        ):
            raise ExtractionValidationError("Match outside quote")


def build_extraction(
    facts: TextFacts,
    *,
    title: str,
    metadata: dict[str, Any],
    source_text: str,
) -> ExtractionOutcome:
    request = ExtractionDraftRequest(
        facts=facts,
        title=title,
        metadata=metadata if isinstance(metadata, dict) else {},
    )
    parsed = EXTRACTION_CHAIN.invoke(request)
    extraction = cast(VacancyExtraction, parsed)
    verify_extraction_evidence(extraction, source_text)
    return ExtractionOutcome(
        extraction=extraction,
        requirement_lines_total=facts.requirement_lines_total,
        requirement_lines_recognized=facts.requirement_lines_recognized,
    )


def extract_vacancy(
    text: str,
    *,
    title: str = "",
    metadata: dict[str, Any] | None = None,
) -> ExtractionOutcome:
    facts = parse_vacancy_text(text)
    return build_extraction(
        facts,
        title=title,
        metadata=metadata or {},
        source_text=text,
    )


__all__ = [
    "AttributeSource",
    "EvidenceSpan",
    "EXTRACTION_CHAIN",
    "ExtractionDraftRequest",
    "ExtractionLimitError",
    "ExtractionOutcome",
    "ExtractionValidationError",
    "Language",
    "Level",
    "MAX_EXTRACTION_MENTIONS",
    "MAX_EXPRESSION_DEPTH",
    "Priority",
    "RequirementMention",
    "SalaryRange",
    "TextFacts",
    "VacancyExtraction",
    "WorkMode",
    "build_extraction",
    "extract_vacancy",
    "parse_vacancy_text",
    "verify_extraction_evidence",
]
