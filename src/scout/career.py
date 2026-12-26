import hashlib
import html
import json
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import and_, bindparam, func, insert, select, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession

from scout.career_extract import (
    LEVEL_STRENGTH,
    PRIORITY_STRENGTH,
    ExtractionLimitError,
    ExtractionOutcome,
    RequirementMention,
    VacancyExtraction,
    build_extraction,
    parse_vacancy_text,
)
from scout.config import Settings
from scout.contacts import (
    CONTACT_URL_RE,
    EMAIL_RE,
    URL_RE,
    contact_spans,
    redact_contacts,
    trim_quote_contacts,
)
from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.db import consistent_read_transaction
from scout.errors import ApiError
from scout.limits import (
    MAX_CAREER_REPORT_CHARS,
    MAX_CAREER_REPORT_MATCHED_VERSIONS,
    MAX_CAREER_REPORT_UNIQUE_DOCUMENTS,
    MAX_CAREER_REQUIREMENT_MENTIONS,
    MAX_CAREER_SCAN_CHARS,
    MAX_CAREER_SCAN_VERSIONS,
    PROFILE_CANDIDATE_POOL,
    PROFILE_EVIDENCE_QUOTA,
)
from scout.models import (
    CareerReport,
    CareerReportDocument,
    CareerReportProfileEvidence,
    CareerReportRequirement,
    CareerReportVersion,
    Chunk,
    Content,
    RequirementEvidence,
    RequirementOverride,
    Source,
    SourceVersion,
    Workspace,
)
from scout.search import Passage, search_corpus
from scout.skills import (
    CAREER_EXTRACTOR_REV,
    CAREER_SCHEMA_REV,
    SKILL_BY_ID,
    SKILL_DICTIONARY_REV,
    SkillMention,
    match_skills,
    skill_query_text,
)

REPORT_OPERATION = "career_report"
PROFILE_KINDS = ("resume", "project", "course")
PROFILE_SEARCH_CONFIG: dict[str, Any] = {
    "strategy": "lexical",
    "reranker": "none",
    "kinds": list(PROFILE_KINDS),
    "per_skill_evidence_limit": PROFILE_EVIDENCE_QUOTA,
    "candidate_pool_limit": PROFILE_CANDIDATE_POOL,
}
MAX_QUOTE_CHARS = 1000
MAX_HEADING_CHARS = 500
REPORT_LIMIT_ERROR = "report_limit_exceeded"
SCAN_LIMIT_ERROR = "report_scan_limit_exceeded"

PROFILE_POSITIVE = {"resume_experience", "project_practice"}
PROFILE_LEARNING = "learning_only"
PROFILE_NEGATIVE = "negative"
PROFILE_INTENTION = "intention"
PROFILE_UNCLASSIFIED = "unclassified"
PROFILE_CLASSIFICATION_RANK = {
    "resume_experience": 5,
    "project_practice": 5,
    "learning_only": 4,
    "negative": 3,
    "intention": 2,
    "unclassified": 1,
}

LEARNING_WORD_RE = re.compile(
    r"(?<![\w])(course|coursework|training|tutorial|lesson|lecture|learning|learned|"
    r"studied|studying|introductory|education)(?![\w])",
    re.IGNORECASE,
)
LEARNING_RU_CUES = ("учеб", "курс", "обучен", "изуча", "знакомств")
NEGATION_WORD_RE = re.compile(
    r"(?<![\w])(no|not|never|without|none|lack|lacks|lacking|cannot|can't|don't|"
    r"doesn't|didn't|isn't|aren't|wasn't|weren't|haven't|hasn't|hadn't|won't|"
    r"wouldn't|couldn't|shouldn't|mustn't|needn't|mightn't|shan't|ain't|unable)(?![\w])",
    re.IGNORECASE,
)
NEGATION_RU_WORDS = {"нет", "не", "без", "никогда"}
INTENTION_WORD_RE = re.compile(
    r"(?<![\w])(interested|interest|want|wants|wanted|plan|plans|planned|planning|"
    r"goal|target|prefer|prefers|preferred|would|will|could|might|may|should|hope|"
    r"hoping|aim|aspire|wish|if|going|intend|intends|intended|intending|need|needs|"
    r"needed|needing|must|can|shall|consider|considers|considered|considering)"
    r"(?![\w])",
    re.IGNORECASE,
)
INTENTION_PHRASE_RE = re.compile(
    r"(?<![\w])(?:(?:have|has|had)\s+)?yet\s+to(?![\w])|"
    r"(?<![\w])about\s+to(?![\w])|"
    r"(?<![\w])ready\s+to(?![\w])|"
    r"(?<![\w])prepar(?:e|es|ed|ing)\s+to(?![\w])|"
    r"(?<![\w])get(?:ting)?\s+ready\s+to(?![\w])|"
    r"(?<![\w])(?:thought|thinking|look(?:ing)?)\s+(?:about|into)(?![\w])",
    re.IGNORECASE,
)
INTENTION_CONTRACTION_RE = re.compile(
    r"(?<![\w])(?:i|you|we|they|he|she|it)['’](?:ll|d)(?![\w])",
    re.IGNORECASE,
)
QUESTION_START_RE = re.compile(
    r"^(?:can|could|do|does|did|will|would|should|is|are|was|were|have|has|had|"
    r"may|might)\s+(?:i|you|we|they|he|she|it)(?![\w])",
    re.IGNORECASE,
)
INTENTION_RU_CUES = (
    "хочу",
    "хотел",
    "планир",
    "интерес",
    "цель",
    "буду",
    "собираюсь",
    "могу",
    "смогу",
    "если",
    "намерен",
    "хотелось",
)
FAILED_WORD_RE = re.compile(
    r"(?<![\w])(failed|failing|tried|attempted|unable|unfinished|incomplete|"
    r"unsuccessful)(?![\w])",
    re.IGNORECASE,
)
FAILED_PHRASES = ("could not", "couldn't", "did not finish", "didn't finish")
FAILED_RU_CUES = ("не удалось", "пытал", "пробовал", "не смог", "не заверш", "незаверш")
ACTION_VERB_RE = re.compile(
    r"(?<![\w])(?:built|building|build|developed|developing|develop|implemented|"
    r"implementing|implement|wrote|written|writing|write|created|creating|create|"
    r"maintained|maintaining|maintain|design|designed|designing|deployed|deploying|"
    r"deploy|automated|automating|automate|used|using|use|worked|working|"
    r"validated|validating|validate|loaded|loading|load|tested|testing|test|"
    r"integrated|integrating|integrate|evaluated|evaluating|evaluate|analyzed|"
    r"analyzing|analyze|shipped|shipping|ship|delivered|delivering|deliver|owned|"
    r"own|led|configured|configuring|configure|administered|administering|"
    r"administer|scripted|scripting|script|prototyped|prototyping|prototype|"
    r"checked|checking|check|fixed|fixing|fix|optimized|optimizing|optimize|"
    r"migrated|migrating|migrate|architected|architecting|architect|"
    r"разработал[аи]?|реализовал[аи]?|создал[аи]?|писал[аи]?|написал[аи]?|"
    r"автоматизировал[аи]?|использовал[аи]?|внедрил[аи]?|поддерживал[аи]?|"
    r"запустил[аи]?|проверял[аи]?|собирал[аи]?|собрал[аи]?|оценивал[аи]?|"
    r"настроил[аи]?|спроектировал[аи]?|интегрировал[аи]?|протестировал[аи]?|"
    r"развернул[аи]?|администрировал[аи]?|работал[аи]?)(?![\w])",
    re.IGNORECASE,
)
PAST_PARTICIPLE_RE = re.compile(
    r"(?<![\w])(?:built|written|developed|implemented|created|maintained|designed|"
    r"deployed|tested|evaluated|configured|integrated|prototyped|automated|"
    r"разработан[аы]?|реализован[аы]?|создан[аы]?|написан[аы]?|"
    r"автоматизирован[аы]?|внедр[её]н[аы]?)(?![\w])",
    re.IGNORECASE,
)
META_WORD_RE = re.compile(
    r"(?<![\w])(list|lists|plan|plans|idea|ideas|outline|roadmap|checklist|notes?|"
    r"summary|overview|proposal|concept|concepts|research|reading|documentation|"
    r"curriculum|lesson|course|experience|skills?|knowledge|background|expertise|"
    r"portfolio|require|requires|required|requirement|requirements|needed|preferred|"
    r"expected|desired)(?![\w])|(списк|план|иде[яи]|идей|конспект|заметк|"
    r"набросок|обзор|концепц|резюме|исследован|документац|учеб|курс|опыт|навык|требован)",
    re.IGNORECASE,
)
REQUEST_RE = re.compile(
    r"(?<![\w])(?:asked|told|required|supposed|expected|instructed|tasked|assigned|"
    r"requested|needed|had)\s+to(?![\w])|(?<![\w])(?:was|were|am|is|are|been)\s+"
    r"(?:asked|told|required|supposed|expected|instructed|tasked|assigned|requested)"
    r"(?![\w])",
    re.IGNORECASE,
)
PREPOSITION_RE = re.compile(
    r"(?:(?<![\w])(with|using|in|on)\b|(для|с|на)(?![\w]))"
    r"(?:\s+(?:the|a|an))?\s*$",
    re.IGNORECASE,
)
RELATIVE_RE = re.compile(
    r"(?<![\w])(that|which|who|to|для|чтобы|котор\w*)(?![\w])",
    re.IGNORECASE,
)
CONTRAST_RE = re.compile(
    r"(?<![\w])(but|however|while|whereas|но|а)(?![\w])",
    re.IGNORECASE,
)
SUBJECT_CHANGE_RE = re.compile(
    r"(?<![\w])(?:and|but|while|whereas|и|а|но)\s+(?:the|a|an|this|that|these|those|"
    r"it|they|we|he|she|i|you|our|my|their|his|her|its|вакансия|компания|"
    r"работодатель|мы|они|он|она|оно|это|этот|эта|эти|наш|наша|наши|их|его|её|ее)"
    r"(?![\w])|(?<![\w])(?:requires?|needs?|expects?|seeking|looking for|hiring|"
    r"demands?)(?![\w])",
    re.IGNORECASE,
)
OTHER_SUBJECT_RE = re.compile(
    r"(?<![\w])(?:(?:my|our|the|a|an)\s+)?(?:colleague|colleagues|teammate|"
    r"teammates|coworker|coworkers|manager|supervisor|boss|friend|partner|client|"
    r"vendor|team|someone|somebody|he|she|they|developer|developers|engineer|"
    r"engineers|person|people|programmer|programmers|architect|architects|"
    r"analyst|analysts|scientist|scientists|"
    r"other\s+(?:engineer|developer|person))\b",
    re.IGNORECASE,
)
OTHER_AGENT_BY_RE = re.compile(r"(?<![\w])by\s+", re.IGNORECASE)
WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+")
METHOD_WORDS = {
    "model",
    "models",
    "tools",
    "tool",
    "python",
    "code",
    "script",
    "scripts",
    "method",
    "methods",
    "means",
    "hand",
    "way",
    "process",
    "workflow",
    "library",
    "framework",
    "approach",
    "technique",
    "techniques",
    "algorithm",
    "algorithms",
}
PERSON_AGENT_WORDS = {
    "colleague",
    "colleagues",
    "teammate",
    "teammates",
    "coworker",
    "coworkers",
    "manager",
    "supervisor",
    "boss",
    "friend",
    "partner",
    "client",
    "vendor",
    "team",
    "developer",
    "developers",
    "engineer",
    "engineers",
    "person",
    "people",
    "programmer",
    "programmers",
    "architect",
    "architects",
    "analyst",
    "analysts",
    "scientist",
    "scientists",
    "someone",
    "somebody",
    "he",
    "she",
    "they",
    "him",
    "her",
    "them",
}
METHOD_GERUNDS = {
    "using",
    "combining",
    "leveraging",
    "building",
    "writing",
    "implementing",
    "creating",
    "applying",
    "automating",
    "integrating",
    "deploying",
    "working",
    "running",
    "analyzing",
    "evaluating",
    "testing",
    "prototyping",
    "designing",
}
AGENT_NOUN_WORDS = PERSON_AGENT_WORDS | {
    "firm",
    "firms",
    "agency",
    "agencies",
    "consultancy",
    "consultancies",
    "contractor",
    "contractors",
    "consultant",
    "consultants",
    "freelancer",
    "freelancers",
    "specialist",
    "specialists",
    "provider",
    "providers",
    "group",
    "groups",
    "studio",
    "studios",
    "business",
    "businesses",
    "organization",
    "organizations",
    "org",
    "orgs",
    "employer",
    "employers",
    "employee",
    "employees",
    "designer",
    "designers",
    "member",
    "members",
}
NON_AGENT_BY_WORDS = {
    "hand",
    "combining",
    "using",
    "leveraging",
    "building",
    "writing",
    "implementing",
    "creating",
    "applying",
    "automating",
    "integrating",
    "deploying",
    "working",
    "running",
    "default",
    "design",
    "choice",
    "accident",
    "chance",
    "scratch",
    "example",
    "heart",
    "memory",
}
CAPITALIZED_LAST_RE = re.compile(r"(?<![\w])([A-Z][a-z]+)\s*$")
FIRST_PERSON_RE = re.compile(r"(?<![\w])(?:i|we)(?![\w])", re.IGNORECASE)
PROPER_SUBJECT_RE = re.compile(
    r"^\s*(?:(?:[-*•]|\d+[.)])\s+)*"
    r"(?:as\s+(?:an?\s+)?\w+,?\s+)?"
    r"([A-Z][a-z]+)"
    r"(?:\s+(?:has|have|had|was|were|is|are|been|being|successfully|recently|"
    r"previously|already|also|then|just|truly|actually|personally|very|quickly|"
    r"efficiently))*\s*$"
)


def _has_foreign_prefix_subject(prefix: str) -> bool:
    other_positions = [match.start() for match in OTHER_SUBJECT_RE.finditer(prefix)]
    proper = PROPER_SUBJECT_RE.match(prefix)
    if proper is not None and proper.group(1) not in {"I", "We"}:
        other_positions.append(proper.start(1))
    else:
        capitalized = CAPITALIZED_LAST_RE.search(prefix)
        if capitalized is not None and capitalized.group(1) not in {"I", "We", "As", "Then"}:
            other_positions.append(capitalized.start())
    if not other_positions:
        return False
    first_positions = [match.start() for match in FIRST_PERSON_RE.finditer(prefix)]
    if not first_positions:
        return True
    return max(other_positions) > max(first_positions)


def _has_foreign_agent_suffix(suffix: str) -> bool:
    markers = list(OTHER_AGENT_BY_RE.finditer(suffix))
    for index, marker in enumerate(markers):
        phrase_end = markers[index + 1].start() if index + 1 < len(markers) else len(suffix)
        phrase = suffix[marker.end() : phrase_end]
        phrase = re.split(r"[,.;!?]", phrase, maxsplit=1)[0].strip()
        words = WORD_RE.findall(phrase)
        if not words:
            continue
        first = words[0].lower()
        lowers = {word.lower() for word in words}
        if first in {"me", "us", "myself", "ourselves"}:
            continue
        if first in {"using", "combining", "leveraging"}:
            continue
        if ("with" in lowers) and (first in METHOD_GERUNDS or first.endswith("ing")):
            continue
        if lowers & AGENT_NOUN_WORDS:
            return True
        if words[0][:1].isupper():
            return True
        if any(
            word.lower() in NON_AGENT_BY_WORDS
            or word.lower() in METHOD_WORDS
            or word.lower().endswith("ing")
            for word in words
        ):
            continue
        return True
    return False


TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9_+#.]+")


def _now() -> datetime:
    return datetime.now(UTC)


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical_json(value: Any) -> str:
    def convert(item: Any) -> Any:
        if isinstance(item, UUID):
            return str(item)
        if isinstance(item, datetime):
            return item.astimezone(UTC).isoformat().replace("+00:00", "Z")
        if isinstance(item, date):
            return item.isoformat()
        if isinstance(item, dict):
            return {str(key): convert(val) for key, val in item.items()}
        if isinstance(item, (list, tuple)):
            return [convert(val) for val in item]
        return item

    return json.dumps(
        convert(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def compute_report_dedup_key(owner_id: UUID, workspace_id: UUID, client_key: str) -> str:
    return _sha256_hex(f"{owner_id}:{workspace_id}:{REPORT_OPERATION}:{client_key}")


def compute_report_request_hash(workspace_id: UUID, provided_fields: dict[str, Any]) -> str:
    return _sha256_hex(
        _canonical_json({"space_id": str(workspace_id), "provided_fields": provided_fields})
    )


async def _require_personal_workspace(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    *,
    share: bool = False,
) -> Workspace:
    if workspace_id == DEMO_WORKSPACE_ID:
        raise ApiError(
            403,
            "demo_workspace_read_only",
            "The demo workspace is read-only.",
            retryable=False,
        )
    statement = select(Workspace).where(
        Workspace.id == workspace_id,
        Workspace.owner_id == owner_id,
        Workspace.template != "demo",
    )
    if share:
        statement = statement.with_for_update(read=True)
    workspace = (await session.execute(statement)).scalar_one_or_none()
    if workspace is not None:
        return workspace
    existing = (
        await session.execute(
            select(Workspace.id).where(
                Workspace.id == workspace_id,
                Workspace.owner_id == owner_id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        raise ApiError(404, "workspace_not_found", "Resource not found", retryable=False)
    raise ApiError(
        403,
        "demo_workspace_read_only",
        "The demo workspace is read-only.",
        retryable=False,
    )


def _canonical_filters(payload: Any) -> dict[str, Any]:
    return {
        "direction": payload.direction.strip() if payload.direction is not None else None,
        "languages": sorted(payload.languages) if payload.languages is not None else None,
        "work_modes": sorted(payload.work_modes) if payload.work_modes is not None else None,
        "posted_from": payload.posted_from.isoformat() if payload.posted_from is not None else None,
        "posted_to": payload.posted_to.isoformat() if payload.posted_to is not None else None,
    }


def _filter_dates(filters: dict[str, Any]) -> tuple[date | None, date | None]:
    posted_from = date.fromisoformat(filters["posted_from"]) if filters.get("posted_from") else None
    posted_to = date.fromisoformat(filters["posted_to"]) if filters.get("posted_to") else None
    return posted_from, posted_to


def _matches_filters(
    extraction: VacancyExtraction | None,
    filters: dict[str, Any],
    posted_from: date | None,
    posted_to: date | None,
) -> bool:
    has_filter = any(
        filters.get(key) is not None
        for key in ("direction", "languages", "work_modes", "posted_from", "posted_to")
    )
    if extraction is None:
        return not has_filter
    direction = filters.get("direction")
    if direction is not None and (
        extraction.role is None or direction.casefold() not in extraction.role.casefold()
    ):
        return False
    languages = filters.get("languages")
    if languages is not None and extraction.language not in languages:
        return False
    work_modes = filters.get("work_modes")
    if work_modes is not None and extraction.work_mode not in work_modes:
        return False
    if posted_from is not None or posted_to is not None:
        if extraction.posted_at is None:
            return False
        if posted_from is not None and extraction.posted_at < posted_from:
            return False
        if posted_to is not None and extraction.posted_at > posted_to:
            return False
    return True


@dataclass(frozen=True, slots=True)
class _SourceRow:
    source_id: UUID
    source_created_at: datetime
    source_title: str | None
    version_id: UUID
    revision: int
    version_title: str
    metadata: dict[str, Any]
    page_map: dict[str, Any]
    content_hash: str
    normalized_text: str


@dataclass(slots=True)
class _GroupEntry:
    content_hash: str
    normalized_text: str
    matching: list[tuple[_SourceRow, ExtractionOutcome | None, str | None]]
    facts_error: str | None = None
    document_id: UUID = field(default_factory=uuid4)
    document_status: str = "unrecognized"
    unrecognized_reason: str | None = None
    requirement_drafts: list["_RequirementDraft"] = field(default_factory=list)


@dataclass(slots=True)
class _RequirementDraft:
    requirement_id: UUID
    skill_id: str
    skill_label: str
    extracted_priority: str | None
    extracted_level: str
    alternative_only: bool
    priority_conflict: bool
    review_required: bool
    reviewer_value: str | None
    effective_priority: str | None
    expected_version: int
    applied_override_version: int | None
    mentions: list[RequirementMention]


def _resolve_page(page_map: Any, offset: int) -> int | None:
    if not isinstance(page_map, dict):
        return None
    pages = page_map.get("pages")
    if not isinstance(pages, list):
        return None
    for entry in pages:
        if not isinstance(entry, dict):
            continue
        start = entry.get("char_start")
        end = entry.get("char_end")
        page = entry.get("page")
        if type(start) is int and type(end) is int and type(page) is int and start <= offset < end:
            return page
    return None


class _ChunkHeadings:
    def __init__(self, chunks: list[tuple[int, int, str | None]]) -> None:
        ordered = sorted(chunks, key=lambda item: item[0])
        self.entries = ordered
        self.starts = [item[0] for item in ordered]

    def heading_at(self, offset: int) -> str | None:
        index = bisect_right(self.starts, offset) - 1
        if index < 0:
            return None
        start, end, heading = self.entries[index]
        if start <= offset < end and heading is not None and len(heading) <= MAX_HEADING_CHARS:
            return heading
        return None


async def _load_chunk_headings(
    session: AsyncSession,
    workspace_id: UUID,
    version_ids: list[UUID],
) -> dict[UUID, _ChunkHeadings]:
    if not version_ids:
        return {}
    rows = (
        await session.execute(
            select(
                Chunk.source_version_id,
                Chunk.char_start,
                Chunk.char_end,
                Chunk.heading,
            ).where(
                Chunk.workspace_id == workspace_id,
                Chunk.source_version_id.in_(version_ids),
            )
        )
    ).all()
    grouped: dict[UUID, list[tuple[int, int, str | None]]] = {}
    for row in rows:
        grouped.setdefault(row.source_version_id, []).append(
            (int(row.char_start), int(row.char_end), row.heading)
        )
    return {version_id: _ChunkHeadings(items) for version_id, items in grouped.items()}


def _strictest_priority(priorities: list[str]) -> str | None:
    if not priorities:
        return None
    return max(priorities, key=lambda value: PRIORITY_STRENGTH[value])


def _strongest_level(levels: list[str]) -> str:
    if not levels:
        return "unspecified"
    strongest = max(levels, key=lambda value: LEVEL_STRENGTH[value])
    return strongest if LEVEL_STRENGTH[strongest] > 0 else "unspecified"


def _aggregate_requirements(
    extraction: VacancyExtraction,
    *,
    document_id: UUID,
    representative_source_id: UUID,
    content_hash: str,
    overrides: dict[tuple[UUID, str, str, str], RequirementOverride],
) -> list[_RequirementDraft]:
    grouped: dict[str, list[RequirementMention]] = {}
    for mention in extraction.requirements:
        grouped.setdefault(mention.skill_id, []).append(mention)
    drafts: list[_RequirementDraft] = []
    for skill_id in sorted(grouped):
        mentions = grouped[skill_id]
        valid_direct = [
            item for item in mentions if not item.review_required and item.group_id is None
        ]
        valid_alt = [
            item for item in mentions if not item.review_required and item.group_id is not None
        ]
        review_items = [item for item in mentions if item.review_required]
        extracted_priority = _strictest_priority([item.priority for item in valid_direct])
        level_source = valid_direct + valid_alt
        if not level_source:
            level_source = review_items
        extracted_level = _strongest_level([item.level for item in level_source])
        alternative_only = not valid_direct and bool(valid_alt)
        review_required = not valid_direct and not valid_alt and bool(review_items)
        priority_conflict = len({item.priority for item in valid_direct}) > 1
        skill = SKILL_BY_ID[skill_id]
        override = overrides.get(
            (representative_source_id, content_hash, skill_id, SKILL_DICTIONARY_REV)
        )
        if override is not None:
            reviewer_value: str | None = override.reviewer_value
            effective_priority: str | None = override.reviewer_value
            expected_version = override.version
            applied_override_version: int | None = override.version
        else:
            reviewer_value = None
            effective_priority = extracted_priority
            expected_version = 1
            applied_override_version = None
        drafts.append(
            _RequirementDraft(
                requirement_id=uuid4(),
                skill_id=skill_id,
                skill_label=skill.label,
                extracted_priority=extracted_priority,
                extracted_level=extracted_level,
                alternative_only=alternative_only,
                priority_conflict=priority_conflict,
                review_required=review_required,
                reviewer_value=reviewer_value,
                effective_priority=effective_priority,
                expected_version=expected_version,
                applied_override_version=applied_override_version,
                mentions=mentions,
            )
        )
    return drafts


async def _insert_rows(
    session: AsyncSession,
    model: Any,
    rows: list[dict[str, Any]],
) -> None:
    for start in range(0, len(rows), 500):
        batch = rows[start : start + 500]
        if batch:
            await session.execute(insert(model), batch)


async def _build_profile_evidence(
    session: AsyncSession,
    settings: Settings,
    workspace_id: UUID,
    owner_id: UUID,
    report_id: UUID,
    skills: list[str],
    now: datetime,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    version_text_cache: dict[UUID, tuple[str, str]] = {}
    passage_match_cache: dict[tuple[UUID, int, int], list[SkillMention]] = {}
    passage_protected_cache: dict[tuple[UUID, int, int], list[tuple[int, int]]] = {}
    passage_segment_cache: dict[tuple[UUID, int, int], tuple[list[tuple[int, int]], list[int]]] = {}
    for skill_id in skills:
        if skill_id not in SKILL_BY_ID:
            continue
        result = await search_corpus(
            session,
            settings,
            workspace_id,
            owner_id,
            skill_query_text(skill_id),
            None,
            PROFILE_KINDS,
            limit=PROFILE_CANDIDATE_POOL,
            pool_limit=PROFILE_CANDIDATE_POOL,
            strategy="lexical",
            reranker="none",
            include_query_terms=False,
        )
        candidate_map: dict[tuple[UUID, int, int], dict[str, Any]] = {}
        for passage in result.candidates:
            passage_key = (passage.version_id, passage.char_start, passage.char_end)
            all_matches = passage_match_cache.get(passage_key)
            if all_matches is None:
                all_matches = _filter_contact_skill_matches(
                    passage.quote, match_skills(passage.quote)
                )
                passage_match_cache[passage_key] = all_matches
                passage_protected_cache[passage_key] = _protected_spans(passage.quote, all_matches)
            local_matches = [item for item in all_matches if item.skill_id == skill_id]
            if not local_matches:
                continue
            version_info = await _profile_version_info(
                session, workspace_id, passage, version_text_cache
            )
            if version_info is None:
                continue
            version_hash, version_text = version_info
            chunk_text = passage.quote
            if passage.char_start < 0 or passage.char_end > len(version_text):
                continue
            if version_text[passage.char_start : passage.char_end] != chunk_text:
                continue
            cached_segments = passage_segment_cache.get(passage_key)
            if cached_segments is None:
                chunk_protected = passage_protected_cache[passage_key]
                segments = _sentence_segments(chunk_text, chunk_protected)
                cached_segments = (segments, [item[0] for item in segments])
                passage_segment_cache[passage_key] = cached_segments
            segments, segment_starts = cached_segments
            contact_span_cache: dict[tuple[int, int], list[tuple[int, int, bool]]] = {}
            sentence_context_cache: dict[
                tuple[int, int], tuple[list[SkillMention], list[tuple[int, int]]]
            ] = {}
            for local_match in local_matches:
                segment_index = bisect_right(segment_starts, local_match.start) - 1
                if (
                    segment_index >= 0
                    and segments[segment_index][0] <= local_match.start
                    and local_match.end <= segments[segment_index][1]
                ):
                    sentence_start, sentence_end = segments[segment_index]
                else:
                    sentence_start, sentence_end = _sentence_bounds(
                        chunk_text,
                        local_match.start,
                        local_match.end,
                        passage_protected_cache[passage_key],
                    )
                sentence = chunk_text[sentence_start:sentence_end]
                if not sentence:
                    continue
                sentence_key = (sentence_start, sentence_end)
                sentence_context = sentence_context_cache.get(sentence_key)
                if sentence_context is None:
                    sentence_matches = _filter_contact_skill_matches(
                        sentence, match_skills(sentence)
                    )
                    sentence_context = (
                        sentence_matches,
                        _protected_spans(sentence, sentence_matches),
                    )
                    sentence_context_cache[sentence_key] = sentence_context
                classification = classify_profile_evidence(
                    sentence,
                    passage.kind,
                    local_match.start - sentence_start,
                    local_match.end - sentence_start,
                    skill_matches=sentence_context[0],
                    protected_spans=sentence_context[1],
                )
                base_start = passage.char_start + sentence_start
                base_end = passage.char_start + sentence_end
                quote_start, quote_end = _bounded_quote_span(
                    version_text,
                    passage.char_start + local_match.start,
                    passage.char_start + local_match.end,
                    base_start,
                    base_end,
                )
                window_start = max(0, base_start - 60)
                window_end = min(len(version_text), base_end)
                window_key = (window_start, window_end)
                window_text = version_text[window_start:window_end]
                window_spans = contact_span_cache.get(window_key)
                if window_spans is None:
                    window_spans = contact_spans(window_text)
                    contact_span_cache[window_key] = window_spans
                trimmed_start, trimmed_end = trim_quote_contacts(
                    window_text,
                    quote_start - window_start,
                    quote_end - window_start,
                    passage.char_start + local_match.start - window_start,
                    passage.char_start + local_match.end - window_start,
                    MAX_QUOTE_CHARS,
                    window_spans,
                )
                quote_start = window_start + trimmed_start
                quote_end = window_start + trimmed_end
                dedupe_key = (passage.version_id, quote_start, quote_end)
                existing = candidate_map.get(dedupe_key)
                if existing is not None:
                    if (
                        PROFILE_CLASSIFICATION_RANK[classification]
                        > PROFILE_CLASSIFICATION_RANK[existing["classification"]]
                    ):
                        existing["classification"] = classification
                        existing["_positive"] = classification in PROFILE_POSITIVE
                    existing["_rank"] = min(int(existing["_rank"]), passage.rank)
                    continue
                quote = version_text[quote_start:quote_end]
                page = _resolve_page(passage.page_map, quote_start)
                heading = (
                    passage.heading
                    if passage.heading is not None and len(passage.heading) <= MAX_HEADING_CHARS
                    else None
                )
                candidate_map[dedupe_key] = {
                    "id": uuid4(),
                    "report_id": report_id,
                    "workspace_id": workspace_id,
                    "skill_id": skill_id,
                    "skill_label": SKILL_BY_ID[skill_id].label,
                    "source_id": passage.source_id,
                    "source_version_id": passage.version_id,
                    "source_kind": passage.kind,
                    "classification": classification,
                    "char_start": quote_start,
                    "char_end": quote_end,
                    "quote": quote,
                    "page": page,
                    "heading": heading,
                    "content_hash": version_hash,
                    "evidence_lost": False,
                    "evidence_lost_at": None,
                    "created_at": now,
                    "_rank": passage.rank,
                    "_positive": classification in PROFILE_POSITIVE,
                }
        candidates = list(candidate_map.values())
        candidates.sort(
            key=lambda item: (
                0 if item["_positive"] else 1,
                int(item["_rank"]),
                str(item["source_id"]),
                int(item["char_start"]),
            )
        )
        for candidate in candidates[:PROFILE_EVIDENCE_QUOTA]:
            candidate.pop("_rank", None)
            candidate.pop("_positive", None)
            rows.append(candidate)
    return rows


async def _profile_version_info(
    session: AsyncSession,
    workspace_id: UUID,
    passage: Passage,
    cache: dict[UUID, tuple[str, str]],
) -> tuple[str, str] | None:
    cached = cache.get(passage.version_id)
    if cached is not None:
        return cached
    row = (
        await session.execute(
            select(SourceVersion.content_hash, Content.normalized_text)
            .select_from(SourceVersion)
            .join(
                Content,
                and_(
                    Content.workspace_id == SourceVersion.workspace_id,
                    Content.content_hash == SourceVersion.content_hash,
                ),
            )
            .where(
                SourceVersion.workspace_id == workspace_id,
                SourceVersion.source_id == passage.source_id,
                SourceVersion.id == passage.version_id,
            )
        )
    ).first()
    if row is None:
        return None
    value = (str(row.content_hash), str(row.normalized_text))
    cache[passage.version_id] = value
    return value


def _merged_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted(spans)
    merged: list[tuple[int, int]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _filter_contact_skill_matches(
    text: str,
    matches: list[SkillMention],
) -> list[SkillMention]:
    if not matches:
        return matches
    contacts = contact_spans(text)
    if not contacts:
        return matches
    return [
        match
        for match in matches
        if not any(
            match.start < contact_end and match.end > contact_start
            for contact_start, contact_end, _ in contacts
        )
    ]


def _protected_spans(
    text: str,
    skill_matches: list[SkillMention] | None = None,
) -> list[tuple[int, int]]:
    matches = (
        _filter_contact_skill_matches(text, skill_matches)
        if skill_matches is not None
        else _filter_contact_skill_matches(text, match_skills(text))
    )
    spans = [(item.start, item.end) for item in matches]
    for pattern in (EMAIL_RE, CONTACT_URL_RE, URL_RE):
        spans.extend((match.start(), match.end()) for match in pattern.finditer(text))
    return _merged_spans(spans)


def _contains_span(spans: list[tuple[int, int]], index: int) -> bool:
    if not spans:
        return False
    position = bisect_right(spans, (index, 1 << 62)) - 1
    return position >= 0 and spans[position][0] <= index < spans[position][1]


def _sentence_bounds(
    text: str,
    match_start: int,
    match_end: int,
    protected: list[tuple[int, int]] | None = None,
) -> tuple[int, int]:
    protected_spans = protected if protected is not None else _protected_spans(text)

    def is_protected(index: int) -> bool:
        return _contains_span(protected_spans, index)

    start = 0
    for index in range(match_start - 1, -1, -1):
        char = text[index]
        if char in ".!?…\n" and not is_protected(index):
            start = index + 1
            break
    end = len(text)
    for index in range(match_end, len(text)):
        char = text[index]
        if char in ".!?…\n" and not is_protected(index):
            end = index + 1
            break
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if start > match_start:
        start = match_start
    if end < match_end:
        end = match_end
    return start, end


def _sentence_segments(
    text: str,
    protected: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    segments: list[tuple[int, int]] = []
    start = 0
    span_index = 0
    for index, char in enumerate(text):
        while span_index < len(protected) and protected[span_index][1] <= index:
            span_index += 1
        inside = (
            span_index < len(protected)
            and protected[span_index][0] <= index < protected[span_index][1]
        )
        if char in ".!?…\n" and not inside:
            segment_start = start
            segment_end = index + 1
            while segment_start < segment_end and text[segment_start].isspace():
                segment_start += 1
            while segment_end > segment_start and text[segment_end - 1].isspace():
                segment_end -= 1
            if segment_end > segment_start:
                segments.append((segment_start, segment_end))
            start = index + 1
    segment_start = start
    segment_end = len(text)
    while segment_start < segment_end and text[segment_start].isspace():
        segment_start += 1
    while segment_end > segment_start and text[segment_end - 1].isspace():
        segment_end -= 1
    if segment_end > segment_start:
        segments.append((segment_start, segment_end))
    return segments


def _bounded_quote_span(
    text: str,
    match_start: int,
    match_end: int,
    start: int,
    end: int,
) -> tuple[int, int]:
    end = min(end, len(text))
    start = max(0, start)
    if end - start <= MAX_QUOTE_CHARS:
        return start, end
    local_start = max(start, match_start - 350)
    local_end = min(end, local_start + MAX_QUOTE_CHARS)
    if local_end - local_start < MAX_QUOTE_CHARS:
        local_start = max(start, local_end - MAX_QUOTE_CHARS)
    if match_end > local_end:
        local_end = min(end, match_end)
        local_start = max(start, local_end - MAX_QUOTE_CHARS)
    if match_start < local_start:
        local_start = match_start
        local_end = min(end, local_start + MAX_QUOTE_CHARS)
    return local_start, local_end


def _has_word(pattern: re.Pattern[str], text: str) -> bool:
    return pattern.search(text) is not None


def _has_negation(sentence: str, lower: str) -> bool:
    if _has_word(NEGATION_WORD_RE, sentence):
        return True
    tokens = set(TOKEN_RE.findall(lower))
    return any(word in tokens for word in NEGATION_RU_WORDS)


def _has_learning(sentence: str, lower: str) -> bool:
    if _has_word(LEARNING_WORD_RE, sentence):
        return True
    return any(cue in lower for cue in LEARNING_RU_CUES)


def _has_intention(sentence: str, lower: str) -> bool:
    if _has_word(INTENTION_WORD_RE, sentence):
        return True
    if _has_word(INTENTION_CONTRACTION_RE, sentence):
        return True
    if _has_word(INTENTION_PHRASE_RE, sentence):
        return True
    return any(cue in lower for cue in INTENTION_RU_CUES)


def _has_failed_attempt(sentence: str, lower: str) -> bool:
    if _has_word(FAILED_WORD_RE, sentence):
        return True
    if any(phrase in lower for phrase in FAILED_PHRASES):
        return True
    return any(cue in lower for cue in FAILED_RU_CUES)


def _clause_bounds(
    sentence: str,
    match_start: int,
    match_end: int,
    protected: list[tuple[int, int]] | None = None,
) -> tuple[int, int]:
    protected_spans = protected if protected is not None else _protected_spans(sentence)

    def is_protected(index: int) -> bool:
        return _contains_span(protected_spans, index)

    left = 0
    for index in range(match_start - 1, -1, -1):
        char = sentence[index]
        if char in ";:!?\n." and not is_protected(index):
            left = index + 1
            break
    right = len(sentence)
    for index in range(match_end, len(sentence)):
        char = sentence[index]
        if char in ";:!?\n." and not is_protected(index):
            right = index
            break
    for contrast in CONTRAST_RE.finditer(sentence):
        if contrast.end() <= match_start:
            left = max(left, contrast.end())
        elif contrast.start() >= match_end:
            right = min(right, contrast.start())
    return left, right


def _cue_clause_bounds(
    sentence: str,
    match_start: int,
    match_end: int,
    protected: list[tuple[int, int]],
) -> tuple[int, int]:
    def is_protected(index: int) -> bool:
        return _contains_span(protected, index)

    left = 0
    for index in range(match_start - 1, -1, -1):
        if sentence[index] in ";.!?\n" and not is_protected(index):
            left = index + 1
            break
    right = len(sentence)
    for index in range(match_end, len(sentence)):
        if sentence[index] in ";.!?\n" and not is_protected(index):
            right = index + 1
            break
    for contrast in CONTRAST_RE.finditer(sentence):
        if contrast.end() <= match_start:
            left = max(left, contrast.end())
        elif contrast.start() >= match_end:
            right = min(right, contrast.start())
    return left, right


def _meta_between(text: str, start: int, end: int) -> bool:
    if end <= start:
        return False
    return META_WORD_RE.search(text[start:end]) is not None


def _token_slice(text: str, start: int, end: int) -> list[str]:
    return [match.group(0).lower() for match in TOKEN_RE.finditer(text[start:end])]


def _meta_modifies_skill(sentence: str, match_end: int, clause_end: int) -> bool:
    following = _token_slice(sentence, match_end, min(clause_end, match_end + 80))
    return any(META_WORD_RE.search(token) is not None for token in following[:2])


def _association_practice(
    sentence: str,
    clause_start: int,
    clause_end: int,
    match_start: int,
    match_end: int,
    skill_matches: list[SkillMention],
) -> bool:
    if _meta_modifies_skill(sentence, match_end, clause_end):
        return False
    action_matches = list(ACTION_VERB_RE.finditer(sentence, clause_start, clause_end))
    if not action_matches:
        return False
    for action in action_matches:
        action_start, action_end = action.start(), action.end()
        if action.group(0).lower() == "design":
            before_action = sentence[clause_start:action_start]
            if (
                FIRST_PERSON_RE.search(before_action) is None
                or re.search(
                    r"(?i)(?<![\w])(?:a|an|the|this|that|these|those|my|our|your|"
                    r"their|his|her|its|some|any|no)\s+$",
                    before_action,
                )
                is not None
            ):
                continue
        if _has_foreign_prefix_subject(sentence[clause_start:action_start]):
            continue
        if _has_foreign_agent_suffix(sentence[action_end:clause_end]):
            continue
        if action_end <= match_start:
            before_gap = sentence[action_end:match_start]
            if before_gap.lstrip().lower().startswith(("of ", "of\t")):
                continue
            if SUBJECT_CHANGE_RE.search(before_gap):
                continue
            if _meta_between(sentence, action_end, match_start):
                continue
            other_before = any(
                other.start >= action_end
                and other.end <= match_start
                and other.start != match_start
                for other in skill_matches
            )
            if not other_before:
                return True
            if PREPOSITION_RE.search(before_gap):
                return True
        elif action_start >= match_end:
            gap = sentence[match_end:action_start]
            if SUBJECT_CHANGE_RE.search(gap):
                continue
            if _meta_between(sentence, match_end, action_start):
                continue
            other_between = any(
                other.start >= match_end and other.end <= action_start for other in skill_matches
            )
            if other_between:
                continue
            if RELATIVE_RE.search(gap):
                return True
            tokens_between = _token_slice(sentence, match_end, action_start)
            if len(tokens_between) <= 2 and PAST_PARTICIPLE_RE.search(
                sentence, action_start, action_end
            ):
                return True
    return False


def classify_profile_evidence(
    sentence: str,
    source_kind: str,
    match_start: int,
    match_end: int,
    *,
    skill_matches: list[SkillMention] | None = None,
    protected_spans: list[tuple[int, int]] | None = None,
) -> str:
    if skill_matches is not None:
        if not any(item.start == match_start and item.end == match_end for item in skill_matches):
            return PROFILE_UNCLASSIFIED
        protected_context = (
            protected_spans
            if protected_spans is not None
            else _protected_spans(sentence, skill_matches)
        )
    else:
        if any(
            match_start < contact_end and match_end > contact_start
            for contact_start, contact_end, _ in contact_spans(sentence)
        ):
            return PROFILE_UNCLASSIFIED
        protected_context = (
            protected_spans if protected_spans is not None else _protected_spans(sentence)
        )
    cue_start, cue_end = _cue_clause_bounds(sentence, match_start, match_end, protected_context)
    cue_sentence = sentence[cue_start:cue_end].replace("\u2019", "'").replace("\u2018", "'")
    lower = cue_sentence.lower()
    if source_kind == "course":
        return PROFILE_LEARNING
    if _has_learning(cue_sentence, lower):
        return PROFILE_LEARNING
    if _has_negation(cue_sentence, lower):
        return PROFILE_NEGATIVE
    stripped_cue = cue_sentence.strip()
    if stripped_cue.endswith("?") or QUESTION_START_RE.search(stripped_cue):
        return PROFILE_UNCLASSIFIED
    if _has_word(REQUEST_RE, cue_sentence):
        return PROFILE_UNCLASSIFIED
    if _has_intention(cue_sentence, lower):
        return PROFILE_INTENTION
    if _has_failed_attempt(cue_sentence, lower):
        return PROFILE_NEGATIVE
    clause_start, clause_end = _clause_bounds(sentence, match_start, match_end, protected_context)
    matches = (
        skill_matches
        if skill_matches is not None
        else _filter_contact_skill_matches(sentence, match_skills(sentence))
    )
    if _association_practice(
        sentence,
        clause_start,
        clause_end,
        match_start,
        match_end,
        matches,
    ):
        return "resume_experience" if source_kind == "resume" else "project_practice"
    return PROFILE_UNCLASSIFIED


async def _build_report(
    session: AsyncSession,
    settings: Settings,
    workspace: Workspace,
    owner_id: UUID,
    filters: dict[str, Any],
    dedup_key: str,
    request_hash: str,
    now: datetime,
) -> CareerReport:
    scope_conditions = (
        Source.workspace_id == workspace.id,
        Source.owner_id == owner_id,
        Source.kind == "vacancy",
        Source.deleted_at.is_(None),
        Source.archived_at.is_(None),
        Source.excluded.is_(False),
    )
    version_count = int(
        (
            await session.execute(
                select(func.count(SourceVersion.id))
                .select_from(Source)
                .join(
                    SourceVersion,
                    and_(
                        SourceVersion.workspace_id == Source.workspace_id,
                        SourceVersion.source_id == Source.id,
                        SourceVersion.id == Source.current_version_id,
                    ),
                )
                .where(*scope_conditions)
            )
        ).scalar_one()
    )
    if version_count > MAX_CAREER_SCAN_VERSIONS:
        raise ApiError(
            422,
            SCAN_LIMIT_ERROR,
            "Scanned vacancy corpus exceeds the report scan limit.",
            retryable=False,
        )
    distinct_chars_subquery = (
        select(
            SourceVersion.content_hash.label("content_hash"),
            func.length(Content.normalized_text).label("char_count"),
        )
        .select_from(Source)
        .join(
            SourceVersion,
            and_(
                SourceVersion.workspace_id == Source.workspace_id,
                SourceVersion.source_id == Source.id,
                SourceVersion.id == Source.current_version_id,
            ),
        )
        .join(
            Content,
            and_(
                Content.workspace_id == SourceVersion.workspace_id,
                Content.content_hash == SourceVersion.content_hash,
            ),
        )
        .where(*scope_conditions)
        .group_by(SourceVersion.content_hash, Content.normalized_text)
        .subquery()
    )
    scan_chars = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(distinct_chars_subquery.c.char_count), 0))
            )
        ).scalar_one()
    )
    if scan_chars > MAX_CAREER_SCAN_CHARS:
        raise ApiError(
            422,
            SCAN_LIMIT_ERROR,
            "Scanned vacancy corpus exceeds the report scan limit.",
            retryable=False,
        )
    statement = (
        select(
            Source.id.label("source_id"),
            Source.created_at.label("source_created_at"),
            Source.title.label("source_title"),
            SourceVersion.id.label("version_id"),
            SourceVersion.revision.label("revision"),
            SourceVersion.title.label("version_title"),
            SourceVersion.doc_metadata.label("metadata"),
            SourceVersion.page_map.label("page_map"),
            SourceVersion.content_hash.label("content_hash"),
        )
        .select_from(Source)
        .join(
            SourceVersion,
            and_(
                SourceVersion.workspace_id == Source.workspace_id,
                SourceVersion.source_id == Source.id,
                SourceVersion.id == Source.current_version_id,
            ),
        )
        .where(*scope_conditions)
        .order_by(Source.created_at.asc(), Source.id.asc(), SourceVersion.id.asc())
        .limit(MAX_CAREER_SCAN_VERSIONS + 1)
    )
    raw_rows = list((await session.execute(statement)).all())
    if len(raw_rows) > MAX_CAREER_SCAN_VERSIONS:
        raise ApiError(
            422,
            SCAN_LIMIT_ERROR,
            "Scanned vacancy corpus exceeds the report scan limit.",
            retryable=False,
        )
    hash_values = sorted({str(item.content_hash) for item in raw_rows})
    text_by_hash: dict[str, str] = {}
    if hash_values:
        text_rows = (
            await session.execute(
                select(Content.content_hash, Content.normalized_text).where(
                    Content.workspace_id == workspace.id,
                    Content.content_hash.in_(hash_values),
                )
            )
        ).all()
        text_by_hash = {str(row.content_hash): str(row.normalized_text) for row in text_rows}
    rows: list[_SourceRow] = []
    for raw_row in raw_rows:
        metadata: Any = raw_row.metadata
        page_map: Any = raw_row.page_map
        text_value = text_by_hash.get(str(raw_row.content_hash))
        if text_value is None:
            raise ApiError(
                500,
                "internal_error",
                "Stored source content is unavailable.",
                retryable=True,
            )
        rows.append(
            _SourceRow(
                source_id=raw_row.source_id,
                source_created_at=raw_row.source_created_at,
                source_title=raw_row.source_title,
                version_id=raw_row.version_id,
                revision=int(raw_row.revision),
                version_title=raw_row.version_title,
                metadata=dict(metadata) if isinstance(metadata, dict) else {},
                page_map=dict(page_map) if isinstance(page_map, dict) else {},
                content_hash=str(raw_row.content_hash),
                normalized_text=text_value,
            )
        )
    grouped_rows: dict[str, list[_SourceRow]] = {}
    group_texts: dict[str, str] = {}
    for source_row in rows:
        grouped_rows.setdefault(source_row.content_hash, []).append(source_row)
        group_texts[source_row.content_hash] = source_row.normalized_text
    if sum(len(value) for value in group_texts.values()) > MAX_CAREER_SCAN_CHARS:
        raise ApiError(
            422,
            SCAN_LIMIT_ERROR,
            "Scanned vacancy corpus exceeds the report scan limit.",
            retryable=False,
        )
    posted_from, posted_to = _filter_dates(filters)
    groups: list[_GroupEntry] = []
    matched_sources = 0
    matched_chars = 0
    total_mentions = 0
    for content_hash, group_rows in grouped_rows.items():
        normalized_text = group_texts[content_hash]
        facts_error: str | None = None
        facts: Any | None = None
        try:
            facts = parse_vacancy_text(normalized_text)
        except ExtractionLimitError:
            facts_error = "extraction_limit_exceeded"
        except (ValueError, ValidationError):
            facts_error = "extraction_invalid"
        matching: list[tuple[_SourceRow, ExtractionOutcome | None, str | None]] = []
        for source_row in group_rows:
            outcome: ExtractionOutcome | None = None
            error_code: str | None = facts_error
            if facts is not None:
                try:
                    outcome = build_extraction(
                        facts,
                        title=source_row.version_title or source_row.source_title or "",
                        metadata=source_row.metadata,
                        source_text=normalized_text,
                    )
                except ExtractionLimitError:
                    error_code = "extraction_limit_exceeded"
                except (ValueError, ValidationError):
                    error_code = "extraction_invalid"
            extraction = outcome.extraction if outcome is not None else None
            if _matches_filters(extraction, filters, posted_from, posted_to):
                matching.append((source_row, outcome, error_code))
        if not matching:
            continue
        matched_sources += len(matching)
        unique_documents = len(groups) + 1
        if matched_sources > MAX_CAREER_REPORT_MATCHED_VERSIONS:
            raise ApiError(
                422,
                REPORT_LIMIT_ERROR,
                "Matched report selection exceeds the report limit.",
                retryable=False,
            )
        if unique_documents > MAX_CAREER_REPORT_UNIQUE_DOCUMENTS:
            raise ApiError(
                422,
                REPORT_LIMIT_ERROR,
                "Matched report selection exceeds the report limit.",
                retryable=False,
            )
        matched_chars += len(normalized_text)
        if matched_chars > MAX_CAREER_REPORT_CHARS:
            raise ApiError(
                422,
                REPORT_LIMIT_ERROR,
                "Matched report selection exceeds the report limit.",
                retryable=False,
            )
        representative_row, representative_outcome, representative_error = matching[0]
        if representative_outcome is not None:
            total_mentions += len(representative_outcome.extraction.requirements)
            if total_mentions > MAX_CAREER_REQUIREMENT_MENTIONS:
                raise ApiError(
                    422,
                    REPORT_LIMIT_ERROR,
                    "Matched report selection exceeds the report limit.",
                    retryable=False,
                )
        entry = _GroupEntry(
            content_hash=content_hash,
            normalized_text=normalized_text,
            matching=matching,
            facts_error=facts_error,
        )
        if representative_outcome is None:
            entry.document_status = "unrecognized"
            entry.unrecognized_reason = representative_error or "extraction_invalid"
        elif not representative_outcome.extraction.requirements:
            entry.document_status = "unrecognized"
            entry.unrecognized_reason = "no_requirements"
        else:
            entry.document_status = "validated"
            entry.unrecognized_reason = None
        groups.append(entry)

    overrides = list(
        (
            await session.execute(
                select(RequirementOverride).where(RequirementOverride.workspace_id == workspace.id)
            )
        )
        .scalars()
        .all()
    )
    override_map = {
        (item.source_id, item.content_hash, item.skill_id, item.dictionary_rev): item
        for item in overrides
    }
    rep_version_ids = list({entry.matching[0][0].version_id for entry in groups if entry.matching})
    headings = await _load_chunk_headings(session, workspace.id, rep_version_ids)

    report_id = uuid4()
    report = CareerReport(
        id=report_id,
        workspace_id=workspace.id,
        owner_id=owner_id,
        operation=REPORT_OPERATION,
        dedup_key=dedup_key,
        request_hash=request_hash,
        filters=filters,
        dictionary_rev=SKILL_DICTIONARY_REV,
        extractor_rev=CAREER_EXTRACTOR_REV,
        schema_rev=CAREER_SCHEMA_REV,
        profile_search_config=PROFILE_SEARCH_CONFIG,
        matched_sources=matched_sources,
        matched_unique_documents=len(groups),
        duplicates_removed=matched_sources - len(groups),
        valid_unique_documents=sum(1 for entry in groups if entry.document_status == "validated"),
        unrecognized_unique_documents=sum(
            1 for entry in groups if entry.document_status == "unrecognized"
        ),
        evidence_lost=False,
        evidence_lost_at=None,
        created_at=now,
        updated_at=now,
    )
    session.add(report)
    await session.flush()

    document_rows: list[dict[str, Any]] = []
    version_rows: list[dict[str, Any]] = []
    requirement_rows: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    validated_skills: set[str] = set()
    for entry in groups:
        rep_row, rep_outcome, _ = entry.matching[0]
        extraction = rep_outcome.extraction if rep_outcome is not None else None
        entry.requirement_drafts = []
        if entry.document_status == "validated" and extraction is not None:
            entry.requirement_drafts = _aggregate_requirements(
                extraction,
                document_id=entry.document_id,
                representative_source_id=rep_row.source_id,
                content_hash=entry.content_hash,
                overrides=override_map,
            )
        salary = extraction.salary if extraction is not None else None
        document_rows.append(
            {
                "id": entry.document_id,
                "report_id": report_id,
                "workspace_id": workspace.id,
                "content_hash": entry.content_hash,
                "representative_source_id": rep_row.source_id,
                "representative_version_id": rep_row.version_id,
                "representative_revision": rep_row.revision,
                "extraction_status": entry.document_status,
                "unrecognized_reason": entry.unrecognized_reason,
                "role": extraction.role if extraction is not None else None,
                "employer": extraction.employer if extraction is not None else None,
                "work_mode": extraction.work_mode if extraction is not None else None,
                "language": extraction.language if extraction is not None else None,
                "posted_at": extraction.posted_at if extraction is not None else None,
                "salary_min": salary.amount_min if salary is not None else None,
                "salary_max": salary.amount_max if salary is not None else None,
                "salary_currency": salary.currency if salary is not None else None,
                "role_source": extraction.role_source if extraction is not None else None,
                "employer_source": (extraction.employer_source if extraction is not None else None),
                "work_mode_source": (
                    extraction.work_mode_source if extraction is not None else None
                ),
                "language_source": (extraction.language_source if extraction is not None else None),
                "posted_at_source": (
                    extraction.posted_at_source if extraction is not None else None
                ),
                "salary_source": extraction.salary_source if extraction is not None else None,
                "requirement_lines_total": (
                    rep_outcome.requirement_lines_total if rep_outcome is not None else 0
                ),
                "requirement_lines_recognized": (
                    rep_outcome.requirement_lines_recognized if rep_outcome is not None else 0
                ),
                "evidence_lost": False,
                "evidence_lost_at": None,
                "created_at": now,
                "updated_at": now,
            }
        )
        for version_row, _, _ in entry.matching:
            version_rows.append(
                {
                    "id": uuid4(),
                    "report_id": report_id,
                    "workspace_id": workspace.id,
                    "document_id": entry.document_id,
                    "source_id": version_row.source_id,
                    "source_version_id": version_row.version_id,
                    "source_created_at": version_row.source_created_at,
                    "revision": version_row.revision,
                    "content_hash": version_row.content_hash,
                    "representative": version_row.version_id == rep_row.version_id,
                    "evidence_lost": False,
                    "evidence_lost_at": None,
                    "created_at": now,
                }
            )
        if entry.document_status == "validated" and extraction is not None:
            for draft in entry.requirement_drafts:
                validated_skills.add(draft.skill_id)
                requirement_rows.append(
                    {
                        "id": draft.requirement_id,
                        "report_id": report_id,
                        "workspace_id": workspace.id,
                        "document_id": entry.document_id,
                        "skill_id": draft.skill_id,
                        "skill_label": draft.skill_label,
                        "dictionary_rev": SKILL_DICTIONARY_REV,
                        "extracted_priority": draft.extracted_priority,
                        "extracted_level": draft.extracted_level,
                        "alternative_only": draft.alternative_only,
                        "priority_conflict": draft.priority_conflict,
                        "review_required": draft.review_required,
                        "reviewer_value": draft.reviewer_value,
                        "effective_priority": draft.effective_priority,
                        "expected_version": draft.expected_version,
                        "applied_override_version": draft.applied_override_version,
                        "evidence_lost": False,
                        "evidence_lost_at": None,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                heading_index = headings.get(rep_row.version_id)
                for mention in draft.mentions:
                    evidence = mention.evidence
                    page = _resolve_page(rep_row.page_map, evidence.char_start)
                    heading = (
                        heading_index.heading_at(evidence.match_char_start)
                        if heading_index is not None
                        else None
                    )
                    evidence_rows.append(
                        {
                            "id": uuid4(),
                            "requirement_id": draft.requirement_id,
                            "report_id": report_id,
                            "workspace_id": workspace.id,
                            "document_id": entry.document_id,
                            "char_start": evidence.char_start,
                            "char_end": evidence.char_end,
                            "match_char_start": evidence.match_char_start,
                            "match_char_end": evidence.match_char_end,
                            "quote": evidence.quote,
                            "page": page,
                            "heading": heading,
                            "content_hash": entry.content_hash,
                            "priority": mention.priority,
                            "level": mention.level,
                            "group_id": mention.group_id,
                            "alternative_index": mention.alternative_index,
                            "review_required": mention.review_required,
                            "evidence_lost": False,
                            "evidence_lost_at": None,
                            "created_at": now,
                        }
                    )

    await _insert_rows(session, CareerReportDocument, document_rows)
    await _insert_rows(session, CareerReportVersion, version_rows)
    await _insert_rows(session, CareerReportRequirement, requirement_rows)
    await _insert_rows(session, RequirementEvidence, evidence_rows)

    if validated_skills:
        profile_rows = await _build_profile_evidence(
            session,
            settings,
            workspace.id,
            owner_id,
            report_id,
            sorted(validated_skills),
            now,
        )
        await _insert_rows(session, CareerReportProfileEvidence, profile_rows)
    return report


async def create_career_report(
    session: AsyncSession,
    settings: Settings,
    *,
    workspace_id: UUID,
    owner_id: UUID,
    client_key: str,
    payload: Any,
    provided_fields: dict[str, Any],
) -> dict[str, Any]:
    dedup_key = compute_report_dedup_key(owner_id, workspace_id, client_key)
    request_hash = compute_report_request_hash(workspace_id, provided_fields)
    filters = _canonical_filters(payload)
    now = _now()
    result: dict[str, Any]
    async with session.begin():
        workspace = await _require_personal_workspace(session, workspace_id, owner_id, share=True)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": (f"career-report:{owner_id}:{workspace_id}:{dedup_key}")},
        )
        existing = (
            await session.execute(
                select(CareerReport).where(
                    CareerReport.owner_id == owner_id,
                    CareerReport.workspace_id == workspace_id,
                    CareerReport.operation == REPORT_OPERATION,
                    CareerReport.dedup_key == dedup_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.request_hash != request_hash:
                raise ApiError(
                    409,
                    "idempotency_conflict",
                    "Idempotency key was reused with a different request body.",
                    retryable=False,
                )
            result = await _career_report_out(session, existing)
        else:
            report = await _build_report(
                session,
                settings,
                workspace,
                owner_id,
                filters,
                dedup_key,
                request_hash,
                now,
            )
            result = await _career_report_out(session, report)
    return result


async def _live_counts(
    session: AsyncSession,
    report: CareerReport,
) -> dict[str, int]:
    rows = (
        await session.execute(
            select(
                func.count()
                .filter(
                    CareerReportDocument.extraction_status == "validated",
                    CareerReportDocument.evidence_lost.is_(False),
                )
                .label("valid"),
                func.count()
                .filter(
                    CareerReportDocument.extraction_status == "unrecognized",
                    CareerReportDocument.evidence_lost.is_(False),
                )
                .label("unrecognized"),
                func.count().filter(CareerReportDocument.evidence_lost.is_(True)).label("lost"),
            ).where(
                CareerReportDocument.report_id == report.id,
                CareerReportDocument.workspace_id == report.workspace_id,
            )
        )
    ).one()
    return {
        "valid": int(rows.valid),
        "unrecognized": int(rows.unrecognized),
        "lost": int(rows.lost),
    }


async def _matrix_rows(
    session: AsyncSession,
    report: CareerReport,
    n: int,
) -> list[dict[str, Any]]:
    sql = """
        WITH base AS (
            SELECT
                r.skill_id AS skill_id,
                r.skill_label AS skill_label,
                r.dictionary_rev AS dictionary_rev,
                r.review_required AS review_required,
                r.reviewer_value AS reviewer_value,
                r.priority_conflict AS priority_conflict,
                COALESCE(r.reviewer_value, r.extracted_priority) AS effective_priority
            FROM career_report_requirements r
            JOIN career_report_documents d
              ON d.id = r.document_id
             AND d.report_id = r.report_id
             AND d.workspace_id = r.workspace_id
            WHERE r.report_id = :report_id
              AND r.workspace_id = :workspace_id
              AND d.extraction_status = 'validated'
              AND NOT d.evidence_lost
              AND NOT r.evidence_lost
        )
        SELECT
            skill_id,
            max(skill_label) AS skill_label,
            max(dictionary_rev) AS dictionary_rev,
            count(*) FILTER (
                WHERE effective_priority = 'required'
                  AND (NOT review_required OR reviewer_value IS NOT NULL)
            ) AS required_count,
            count(*) FILTER (
                WHERE effective_priority = 'preferred'
                  AND (NOT review_required OR reviewer_value IS NOT NULL)
            ) AS preferred_count,
            count(*) FILTER (
                WHERE effective_priority = 'ambiguous'
                  AND (NOT review_required OR reviewer_value IS NOT NULL)
            ) AS ambiguous_count,
            count(*) FILTER (
                WHERE effective_priority IS NULL AND NOT review_required
            ) AS alternative_count,
            count(*) FILTER (
                WHERE review_required AND reviewer_value IS NULL
            ) AS unresolved_count,
            count(*) FILTER (WHERE priority_conflict) AS conflict_count,
            CASE WHEN :n > 0 THEN
                count(*) FILTER (
                    WHERE effective_priority = 'required'
                      AND (NOT review_required OR reviewer_value IS NOT NULL)
                )::float8 / :n
            ELSE NULL END AS required_share,
            CASE WHEN :n > 0 THEN
                count(*) FILTER (
                    WHERE effective_priority = 'preferred'
                      AND (NOT review_required OR reviewer_value IS NOT NULL)
                )::float8 / :n
            ELSE NULL END AS preferred_share,
            CASE WHEN :n > 0 THEN
                count(*) FILTER (
                    WHERE effective_priority = 'ambiguous'
                      AND (NOT review_required OR reviewer_value IS NOT NULL)
                )::float8 / :n
            ELSE NULL END AS ambiguous_share
        FROM base
        GROUP BY skill_id
        ORDER BY required_count DESC, preferred_count DESC, ambiguous_count DESC, skill_id ASC
    """
    statement = text(sql).bindparams(
        bindparam("report_id", type_=PG_UUID(as_uuid=True)),
        bindparam("workspace_id", type_=PG_UUID(as_uuid=True)),
    )
    rows = (
        (
            await session.execute(
                statement,
                {"report_id": report.id, "workspace_id": report.workspace_id, "n": n},
            )
        )
        .mappings()
        .all()
    )
    return [
        {
            "skill_id": row["skill_id"],
            "skill_label": row["skill_label"],
            "dictionary_rev": row["dictionary_rev"],
            "required_count": int(row["required_count"]),
            "preferred_count": int(row["preferred_count"]),
            "ambiguous_count": int(row["ambiguous_count"]),
            "alternative_count": int(row["alternative_count"]),
            "unresolved_count": int(row["unresolved_count"]),
            "conflict_count": int(row["conflict_count"]),
            "required_share": (
                float(row["required_share"]) if row["required_share"] is not None else None
            ),
            "preferred_share": (
                float(row["preferred_share"]) if row["preferred_share"] is not None else None
            ),
            "ambiguous_share": (
                float(row["ambiguous_share"]) if row["ambiguous_share"] is not None else None
            ),
        }
        for row in rows
    ]


def _evidence_out(row: RequirementEvidence) -> dict[str, Any]:
    return {
        "evidence_id": row.id,
        "quote": row.quote,
        "char_start": row.char_start,
        "char_end": row.char_end,
        "match_char_start": row.match_char_start,
        "match_char_end": row.match_char_end,
        "page": row.page,
        "heading": row.heading,
        "content_hash": row.content_hash,
        "priority": row.priority,
        "level": row.level,
        "group_id": row.group_id,
        "alternative_index": row.alternative_index,
        "review_required": row.review_required,
        "evidence_lost": row.evidence_lost,
    }


def _profile_evidence_out(
    row: CareerReportProfileEvidence,
    source_title: str | None,
) -> dict[str, Any]:
    return {
        "evidence_id": row.id,
        "source_id": row.source_id,
        "version_id": row.source_version_id,
        "source_title": source_title,
        "source_kind": row.source_kind,
        "classification": row.classification,
        "quote": row.quote,
        "char_start": row.char_start,
        "char_end": row.char_end,
        "page": row.page,
        "heading": row.heading,
        "content_hash": row.content_hash,
        "evidence_lost": row.evidence_lost,
    }


async def _profile_evidence_by_skill(
    session: AsyncSession,
    report: CareerReport,
) -> dict[str, list[dict[str, Any]]]:
    rows = (
        await session.execute(
            select(CareerReportProfileEvidence, Source.title)
            .outerjoin(
                Source,
                and_(
                    Source.workspace_id == CareerReportProfileEvidence.workspace_id,
                    Source.id == CareerReportProfileEvidence.source_id,
                ),
            )
            .where(
                CareerReportProfileEvidence.report_id == report.id,
                CareerReportProfileEvidence.workspace_id == report.workspace_id,
            )
            .order_by(
                CareerReportProfileEvidence.skill_id.asc(),
                CareerReportProfileEvidence.created_at.asc(),
                CareerReportProfileEvidence.id.asc(),
            )
        )
    ).all()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for evidence, title in rows:
        grouped.setdefault(evidence.skill_id, []).append(_profile_evidence_out(evidence, title))
    return grouped


async def _load_override_map(
    session: AsyncSession,
    workspace_id: UUID,
) -> dict[tuple[str, str, str, str], RequirementOverride]:
    rows = list(
        (
            await session.execute(
                select(RequirementOverride).where(RequirementOverride.workspace_id == workspace_id)
            )
        )
        .scalars()
        .all()
    )
    return {
        (str(item.source_id), item.content_hash, item.skill_id, item.dictionary_rev): item
        for item in rows
    }


def _latest_override_fields(
    requirement: CareerReportRequirement,
    document: CareerReportDocument,
    override_map: dict[tuple[str, str, str, str], RequirementOverride],
) -> tuple[int | None, str | None, bool]:
    if document.evidence_lost or document.content_hash is None:
        return requirement.applied_override_version, requirement.reviewer_value, False
    override = override_map.get(
        (
            str(document.representative_source_id),
            document.content_hash,
            requirement.skill_id,
            requirement.dictionary_rev,
        )
    )
    latest_version = override.version if override is not None else None
    latest_value = override.reviewer_value if override is not None else None
    outdated = requirement.applied_override_version != latest_version
    return latest_version, latest_value, outdated


def _requirement_out(
    requirement: CareerReportRequirement,
    document: CareerReportDocument,
    evidence: list[RequirementEvidence],
    override_map: dict[tuple[str, str, str, str], RequirementOverride],
) -> dict[str, Any]:
    latest_version, latest_value, outdated = _latest_override_fields(
        requirement, document, override_map
    )
    salary = None
    if (
        document.salary_min is not None
        or document.salary_max is not None
        or document.salary_currency is not None
    ):
        salary = {
            "amount_min": document.salary_min,
            "amount_max": document.salary_max,
            "currency": document.salary_currency,
        }
    return {
        "requirement_id": requirement.id,
        "report_id": requirement.report_id,
        "source_id": document.representative_source_id,
        "version_id": document.representative_version_id,
        "revision": document.representative_revision,
        "skill_id": requirement.skill_id,
        "skill_label": requirement.skill_label,
        "dictionary_rev": requirement.dictionary_rev,
        "extracted_priority": requirement.extracted_priority,
        "extracted_level": requirement.extracted_level,
        "effective_priority": requirement.effective_priority,
        "priority_conflict": requirement.priority_conflict,
        "conflict_priorities": sorted(
            {item.priority for item in evidence},
            key=lambda value: -PRIORITY_STRENGTH[value],
        ),
        "alternative_only": requirement.alternative_only,
        "review_required": requirement.review_required,
        "reviewer_value": requirement.reviewer_value,
        "expected_version": requirement.expected_version,
        "applied_override_version": requirement.applied_override_version,
        "latest_override_version": latest_version,
        "latest_reviewer_value": latest_value,
        "override_outdated": outdated,
        "evidence_lost": requirement.evidence_lost or document.evidence_lost,
        "role": document.role,
        "employer": document.employer,
        "work_mode": document.work_mode,
        "language": document.language,
        "posted_at": document.posted_at,
        "salary": salary,
        "evidence": [_evidence_out(item) for item in evidence],
    }


async def _alternative_groups(
    session: AsyncSession,
    report: CareerReport,
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(
                RequirementEvidence,
                CareerReportRequirement,
                CareerReportDocument,
            )
            .join(
                CareerReportRequirement,
                and_(
                    CareerReportRequirement.id == RequirementEvidence.requirement_id,
                    CareerReportRequirement.report_id == RequirementEvidence.report_id,
                    CareerReportRequirement.workspace_id == RequirementEvidence.workspace_id,
                ),
            )
            .join(
                CareerReportDocument,
                and_(
                    CareerReportDocument.id == RequirementEvidence.document_id,
                    CareerReportDocument.report_id == RequirementEvidence.report_id,
                    CareerReportDocument.workspace_id == RequirementEvidence.workspace_id,
                ),
            )
            .where(
                RequirementEvidence.report_id == report.id,
                RequirementEvidence.workspace_id == report.workspace_id,
                RequirementEvidence.group_id.is_not(None),
                RequirementEvidence.evidence_lost.is_(False),
                CareerReportRequirement.evidence_lost.is_(False),
                CareerReportDocument.extraction_status == "validated",
                CareerReportDocument.evidence_lost.is_(False),
            )
            .order_by(
                CareerReportDocument.representative_source_id.asc(),
                RequirementEvidence.char_start.asc(),
                RequirementEvidence.group_id.asc(),
                CareerReportRequirement.skill_id.asc(),
                RequirementEvidence.match_char_start.asc(),
            )
        )
    ).all()
    groups: dict[UUID, dict[str, Any]] = {}
    for evidence, requirement, document in rows:
        group_id = evidence.group_id
        if group_id is None:
            continue
        entry = groups.get(group_id)
        if entry is None:
            entry = {
                "group_id": group_id,
                "source_id": document.representative_source_id,
                "version_id": document.representative_version_id,
                "revision": document.representative_revision,
                "priority": evidence.priority,
                "skills": [],
                "evidence": [],
                "_skill_ids": set(),
            }
            groups[group_id] = entry
        if requirement.skill_id not in entry["_skill_ids"]:
            entry["_skill_ids"].add(requirement.skill_id)
            entry["skills"].append(
                {"skill_id": requirement.skill_id, "skill_label": requirement.skill_label}
            )
        entry["evidence"].append(_evidence_out(evidence))
    result: list[dict[str, Any]] = []
    for entry in groups.values():
        entry.pop("_skill_ids", None)
        result.append(entry)
    return result


async def _conflicts(
    session: AsyncSession,
    report: CareerReport,
    override_map: dict[tuple[str, str, str, str], RequirementOverride],
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(CareerReportRequirement, CareerReportDocument)
            .join(
                CareerReportDocument,
                and_(
                    CareerReportDocument.id == CareerReportRequirement.document_id,
                    CareerReportDocument.report_id == CareerReportRequirement.report_id,
                    CareerReportDocument.workspace_id == CareerReportRequirement.workspace_id,
                ),
            )
            .where(
                CareerReportRequirement.report_id == report.id,
                CareerReportRequirement.workspace_id == report.workspace_id,
                CareerReportRequirement.priority_conflict.is_(True),
                CareerReportRequirement.evidence_lost.is_(False),
                CareerReportDocument.extraction_status == "validated",
                CareerReportDocument.evidence_lost.is_(False),
            )
            .order_by(
                CareerReportDocument.representative_source_id.asc(),
                CareerReportRequirement.skill_id.asc(),
            )
        )
    ).all()
    if not rows:
        return []
    requirement_ids = [requirement.id for requirement, _ in rows]
    evidence_rows = list(
        (
            await session.execute(
                select(RequirementEvidence).where(
                    RequirementEvidence.report_id == report.id,
                    RequirementEvidence.workspace_id == report.workspace_id,
                    RequirementEvidence.requirement_id.in_(requirement_ids),
                    RequirementEvidence.evidence_lost.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    evidence_by_req: dict[UUID, list[RequirementEvidence]] = {}
    for evidence_row in evidence_rows:
        evidence_by_req.setdefault(evidence_row.requirement_id, []).append(evidence_row)
    conflicts: list[dict[str, Any]] = []
    for requirement, document in rows:
        conflict_evidence = evidence_by_req.get(requirement.id, [])
        item = _requirement_out(requirement, document, conflict_evidence, override_map)
        conflicts.append(
            {
                "requirement_id": requirement.id,
                "source_id": document.representative_source_id,
                "version_id": document.representative_version_id,
                "revision": document.representative_revision,
                "skill_id": requirement.skill_id,
                "skill_label": requirement.skill_label,
                "extracted_priority": requirement.extracted_priority,
                "effective_priority": requirement.effective_priority,
                "reviewer_value": requirement.reviewer_value,
                "expected_version": requirement.expected_version,
                "conflict_priorities": item["conflict_priorities"],
                "evidence": [_evidence_out(item) for item in conflict_evidence],
            }
        )
    return conflicts


async def _career_report_out(
    session: AsyncSession,
    report: CareerReport,
) -> dict[str, Any]:
    counts = await _live_counts(session, report)
    n = counts["valid"]
    matrix = await _matrix_rows(session, report, n)
    review_required_rows = (
        await session.execute(
            select(
                CareerReportRequirement.skill_id,
                func.count(RequirementEvidence.id).label("n"),
            )
            .select_from(RequirementEvidence)
            .join(
                CareerReportRequirement,
                and_(
                    CareerReportRequirement.id == RequirementEvidence.requirement_id,
                    CareerReportRequirement.report_id == RequirementEvidence.report_id,
                    CareerReportRequirement.workspace_id == RequirementEvidence.workspace_id,
                ),
            )
            .join(
                CareerReportDocument,
                and_(
                    CareerReportDocument.id == RequirementEvidence.document_id,
                    CareerReportDocument.report_id == RequirementEvidence.report_id,
                    CareerReportDocument.workspace_id == RequirementEvidence.workspace_id,
                ),
            )
            .where(
                RequirementEvidence.report_id == report.id,
                RequirementEvidence.workspace_id == report.workspace_id,
                RequirementEvidence.review_required.is_(True),
                RequirementEvidence.evidence_lost.is_(False),
                CareerReportRequirement.evidence_lost.is_(False),
                CareerReportDocument.extraction_status == "validated",
                CareerReportDocument.evidence_lost.is_(False),
            )
            .group_by(CareerReportRequirement.skill_id)
        )
    ).all()
    review_required_map = {row.skill_id: int(row.n) for row in review_required_rows}
    profile_map = await _profile_evidence_by_skill(session, report)
    skills: list[dict[str, Any]] = []
    recommendations: list[dict[str, Any]] = []
    for row in matrix:
        profile_rows = profile_map.get(row["skill_id"], [])
        confirmed = any(
            not item["evidence_lost"] and item["classification"] in PROFILE_POSITIVE
            for item in profile_rows
        )
        learning_count = sum(
            1
            for item in profile_rows
            if not item["evidence_lost"] and item["classification"] == PROFILE_LEARNING
        )
        row["profile_status"] = "confirmed" if confirmed else "not_confirmed"
        row["profile_evidence_count"] = sum(1 for item in profile_rows if not item["evidence_lost"])
        row["learning_only_count"] = learning_count
        row["review_required_mentions"] = review_required_map.get(row["skill_id"], 0)
        row["profile_evidence"] = profile_rows
        skills.append(row)
        if row["required_count"] > 0 and row["profile_status"] != "confirmed":
            recommendations.append(
                {
                    "skill_id": row["skill_id"],
                    "skill_label": row["skill_label"],
                    "criteria": {
                        "required_count": row["required_count"],
                        "required_share": row["required_share"],
                        "preferred_count": row["preferred_count"],
                        "ambiguous_count": row["ambiguous_count"],
                        "sample_n": n,
                        "profile_status": row["profile_status"],
                        "learning_only_count": row["learning_only_count"],
                        "conflict_count": row["conflict_count"],
                    },
                }
            )
    versions = list(
        (
            await session.execute(
                select(CareerReportVersion)
                .where(
                    CareerReportVersion.report_id == report.id,
                    CareerReportVersion.workspace_id == report.workspace_id,
                )
                .order_by(
                    CareerReportVersion.source_created_at.asc(),
                    CareerReportVersion.source_id.asc(),
                    CareerReportVersion.source_version_id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
    versions_out = [
        {
            "source_id": item.source_id,
            "version_id": item.source_version_id,
            "revision": item.revision,
            "content_hash": item.content_hash,
            "representative": item.representative,
            "evidence_lost": item.evidence_lost,
        }
        for item in versions
    ]
    unrecognized_docs = list(
        (
            await session.execute(
                select(CareerReportDocument)
                .where(
                    CareerReportDocument.report_id == report.id,
                    CareerReportDocument.workspace_id == report.workspace_id,
                    CareerReportDocument.extraction_status == "unrecognized",
                    CareerReportDocument.evidence_lost.is_(False),
                )
                .order_by(
                    CareerReportDocument.representative_source_id.asc(),
                    CareerReportDocument.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
    unrecognized_out = [
        {
            "document_id": item.id,
            "source_id": item.representative_source_id,
            "version_id": item.representative_version_id,
            "revision": item.representative_revision,
            "reason": item.unrecognized_reason,
            "role": item.role,
            "employer": item.employer,
        }
        for item in unrecognized_docs
    ]
    override_map = await _load_override_map(session, report.workspace_id)
    alternatives = await _alternative_groups(session, report)
    conflicts = await _conflicts(session, report, override_map)
    return {
        "report_id": report.id,
        "workspace_id": report.workspace_id,
        "created_at": report.created_at,
        "updated_at": report.updated_at,
        "filters": report.filters,
        "dictionary_rev": report.dictionary_rev,
        "extractor_rev": report.extractor_rev,
        "schema_rev": report.schema_rev,
        "profile_search_config": report.profile_search_config,
        "evidence_lost": report.evidence_lost,
        "evidence_lost_at": report.evidence_lost_at,
        "sample": {
            "matched_sources": report.matched_sources,
            "matched_unique_documents": report.matched_unique_documents,
            "duplicates_removed": report.duplicates_removed,
            "valid_unique_vacancies": n,
            "unrecognized_unique_documents": counts["unrecognized"],
            "lost_unique_vacancies": counts["lost"],
            "snapshot_valid_unique_vacancies": report.valid_unique_documents,
            "snapshot_unrecognized_unique_documents": report.unrecognized_unique_documents,
        },
        "versions": versions_out,
        "unrecognized_documents": unrecognized_out,
        "skills": skills,
        "alternative_groups": alternatives,
        "conflicts": conflicts,
        "recommendations": recommendations,
    }


async def get_career_report(
    session: AsyncSession,
    report_id: UUID,
    owner_id: UUID,
) -> dict[str, Any]:
    async with consistent_read_transaction(session):
        report = (
            await session.execute(
                select(CareerReport).where(
                    CareerReport.id == report_id,
                    CareerReport.owner_id == owner_id,
                )
            )
        ).scalar_one_or_none()
        if report is None:
            raise ApiError(404, "report_not_found", "Resource not found", retryable=False)
        return await _career_report_out(session, report)


async def list_career_reports(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    await _require_personal_workspace(session, workspace_id, owner_id)
    total = int(
        (
            await session.execute(
                select(func.count(CareerReport.id)).where(
                    CareerReport.workspace_id == workspace_id,
                    CareerReport.owner_id == owner_id,
                )
            )
        ).scalar_one()
    )
    rows = list(
        (
            await session.execute(
                select(CareerReport)
                .where(
                    CareerReport.workspace_id == workspace_id,
                    CareerReport.owner_id == owner_id,
                )
                .order_by(CareerReport.created_at.desc(), CareerReport.id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    report_ids = [item.id for item in rows]
    live_map: dict[UUID, int] = {}
    if report_ids:
        live_rows = (
            await session.execute(
                select(
                    CareerReportDocument.report_id,
                    func.count().label("n"),
                )
                .where(
                    CareerReportDocument.report_id.in_(report_ids),
                    CareerReportDocument.extraction_status == "validated",
                    CareerReportDocument.evidence_lost.is_(False),
                )
                .group_by(CareerReportDocument.report_id)
            )
        ).all()
        live_map = {row.report_id: int(row.n) for row in live_rows}
    items = [
        {
            "report_id": item.id,
            "workspace_id": item.workspace_id,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
            "filters": item.filters,
            "dictionary_rev": item.dictionary_rev,
            "extractor_rev": item.extractor_rev,
            "schema_rev": item.schema_rev,
            "evidence_lost": item.evidence_lost,
            "evidence_lost_at": item.evidence_lost_at,
            "matched_sources": item.matched_sources,
            "matched_unique_documents": item.matched_unique_documents,
            "duplicates_removed": item.duplicates_removed,
            "valid_unique_vacancies": live_map.get(item.id, 0),
            "unrecognized_unique_documents": item.unrecognized_unique_documents,
        }
        for item in rows
    ]
    return {
        "items": items,
        "pagination": {"limit": limit, "offset": offset, "total": total},
    }


async def get_skill_detail(
    session: AsyncSession,
    report_id: UUID,
    skill_id: str,
    owner_id: UUID,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    report = (
        await session.execute(
            select(CareerReport).where(
                CareerReport.id == report_id,
                CareerReport.owner_id == owner_id,
            )
        )
    ).scalar_one_or_none()
    if report is None:
        raise ApiError(404, "report_not_found", "Resource not found", retryable=False)
    report_out = await _career_report_out(session, report)
    skill = next(
        (item for item in report_out["skills"] if item["skill_id"] == skill_id),
        None,
    )
    if skill is None:
        raise ApiError(404, "skill_not_found", "Resource not found", retryable=False)
    base = (
        select(CareerReportRequirement, CareerReportDocument)
        .join(
            CareerReportDocument,
            and_(
                CareerReportDocument.id == CareerReportRequirement.document_id,
                CareerReportDocument.report_id == CareerReportRequirement.report_id,
                CareerReportDocument.workspace_id == CareerReportRequirement.workspace_id,
            ),
        )
        .where(
            CareerReportRequirement.report_id == report.id,
            CareerReportRequirement.workspace_id == report.workspace_id,
            CareerReportRequirement.skill_id == skill_id,
        )
    )
    total = int(
        (await session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    )
    rows = (
        await session.execute(
            base.order_by(
                CareerReportDocument.representative_source_id.asc(),
                CareerReportRequirement.id.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
    ).all()
    req_ids = [requirement.id for requirement, _ in rows]
    evidence_by_req: dict[UUID, list[RequirementEvidence]] = {}
    if req_ids:
        evidence_rows = list(
            (
                await session.execute(
                    select(RequirementEvidence)
                    .where(
                        RequirementEvidence.report_id == report.id,
                        RequirementEvidence.workspace_id == report.workspace_id,
                        RequirementEvidence.requirement_id.in_(req_ids),
                    )
                    .order_by(
                        RequirementEvidence.match_char_start.asc(),
                        RequirementEvidence.id.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        for evidence in evidence_rows:
            evidence_by_req.setdefault(evidence.requirement_id, []).append(evidence)
    override_map = await _load_override_map(session, report.workspace_id)
    vacancies = [
        _requirement_out(
            requirement,
            document,
            evidence_by_req.get(requirement.id, []),
            override_map,
        )
        for requirement, document in rows
    ]
    alternative_groups = [
        group
        for group in report_out["alternative_groups"]
        if any(item["skill_id"] == skill_id for item in group["skills"])
    ]
    return {
        "report_id": report.id,
        "workspace_id": report.workspace_id,
        "created_at": report.created_at,
        "skill": skill,
        "vacancies": vacancies,
        "pagination": {"limit": limit, "offset": offset, "total": total},
        "alternative_groups": alternative_groups,
    }


async def patch_requirement(
    session: AsyncSession,
    requirement_id: UUID,
    owner_id: UUID,
    reviewer_value: str,
    expected_version: int,
    expected_global_version: int | None,
) -> dict[str, Any]:
    now = _now()
    result: dict[str, Any]
    async with session.begin():
        pre = (
            await session.execute(
                select(CareerReport.workspace_id)
                .join(
                    CareerReportRequirement,
                    CareerReportRequirement.report_id == CareerReport.id,
                )
                .where(
                    CareerReportRequirement.id == requirement_id,
                    CareerReport.owner_id == owner_id,
                )
            )
        ).first()
        if pre is None:
            raise ApiError(404, "requirement_not_found", "Resource not found", retryable=False)
        workspace_id = cast(UUID, pre.workspace_id)
        workspace = await _require_personal_workspace(session, workspace_id, owner_id, share=True)
        initial = (
            await session.execute(
                select(CareerReportRequirement, CareerReportDocument)
                .join(
                    CareerReportDocument,
                    and_(
                        CareerReportDocument.id == CareerReportRequirement.document_id,
                        CareerReportDocument.report_id == CareerReportRequirement.report_id,
                        CareerReportDocument.workspace_id == CareerReportRequirement.workspace_id,
                    ),
                )
                .join(
                    CareerReport,
                    and_(
                        CareerReport.id == CareerReportRequirement.report_id,
                        CareerReport.workspace_id == CareerReportRequirement.workspace_id,
                    ),
                )
                .where(
                    CareerReportRequirement.id == requirement_id,
                    CareerReportRequirement.workspace_id == workspace.id,
                    CareerReport.owner_id == owner_id,
                )
            )
        ).first()
        if initial is None:
            raise ApiError(404, "requirement_not_found", "Resource not found", retryable=False)
        initial_requirement, initial_doc = initial
        if initial_requirement.evidence_lost or initial_doc.evidence_lost:
            raise ApiError(
                409,
                "requirement_evidence_lost",
                "Requirement evidence has been lost.",
                retryable=False,
            )
        if initial_doc.content_hash is None:
            raise ApiError(
                409,
                "requirement_evidence_lost",
                "Requirement evidence has been lost.",
                retryable=False,
            )
        override_key = (
            f"override:{workspace.id}:{initial_doc.representative_source_id}:"
            f"{initial_doc.content_hash}:{initial_requirement.skill_id}:"
            f"{initial_requirement.dictionary_rev}"
        )
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": override_key},
        )
        locked = (
            await session.execute(
                select(CareerReportRequirement, CareerReportDocument)
                .join(
                    CareerReportDocument,
                    and_(
                        CareerReportDocument.id == CareerReportRequirement.document_id,
                        CareerReportDocument.report_id == CareerReportRequirement.report_id,
                        CareerReportDocument.workspace_id == CareerReportRequirement.workspace_id,
                    ),
                )
                .where(CareerReportRequirement.id == requirement_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).one()
        requirement, document = locked
        if requirement.evidence_lost or document.evidence_lost or document.content_hash is None:
            raise ApiError(
                409,
                "requirement_evidence_lost",
                "Requirement evidence has been lost.",
                retryable=False,
            )
        if requirement.expected_version != expected_version:
            raise ApiError(
                409,
                "requirement_version_conflict",
                "Requirement version does not match.",
                retryable=False,
            )
        override = (
            await session.execute(
                select(RequirementOverride).where(
                    RequirementOverride.workspace_id == workspace.id,
                    RequirementOverride.source_id == document.representative_source_id,
                    RequirementOverride.content_hash == document.content_hash,
                    RequirementOverride.skill_id == requirement.skill_id,
                    RequirementOverride.dictionary_rev == requirement.dictionary_rev,
                )
            )
        ).scalar_one_or_none()
        current_global_version = override.version if override is not None else None
        if expected_global_version != current_global_version:
            raise ApiError(
                409,
                "requirement_version_conflict",
                "Global override version does not match.",
                retryable=False,
            )
        new_version = max(current_global_version or 1, expected_version) + 1
        if override is None:
            override = RequirementOverride(
                id=uuid4(),
                workspace_id=workspace.id,
                source_id=document.representative_source_id,
                source_version_id=document.representative_version_id,
                content_hash=document.content_hash,
                skill_id=requirement.skill_id,
                dictionary_rev=requirement.dictionary_rev,
                reviewer_value=reviewer_value,
                version=new_version,
                created_at=now,
                updated_at=now,
            )
            session.add(override)
        else:
            override.source_version_id = document.representative_version_id
            override.reviewer_value = reviewer_value
            override.version = new_version
            override.updated_at = now
        requirement.reviewer_value = reviewer_value
        requirement.effective_priority = reviewer_value
        requirement.expected_version = new_version
        requirement.applied_override_version = new_version
        requirement.updated_at = now
        await session.flush()
        evidence = list(
            (
                await session.execute(
                    select(RequirementEvidence)
                    .where(
                        RequirementEvidence.requirement_id == requirement.id,
                        RequirementEvidence.report_id == requirement.report_id,
                        RequirementEvidence.workspace_id == requirement.workspace_id,
                    )
                    .order_by(
                        RequirementEvidence.match_char_start.asc(),
                        RequirementEvidence.id.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        override_map = await _load_override_map(session, workspace.id)
        result = _requirement_out(requirement, document, evidence, override_map)
    return result


def _resolve_survivor_representative(
    versions: list[CareerReportVersion],
    deleted_source_id: UUID,
) -> CareerReportVersion | None:
    survivors = [
        item for item in versions if not item.evidence_lost and item.source_id != deleted_source_id
    ]
    if not survivors:
        return None
    return min(
        survivors,
        key=lambda item: (item.source_created_at, str(item.source_id), str(item.source_version_id)),
    )


async def _rescrub_profile_evidence(
    session: AsyncSession,
    workspace_id: UUID,
    source_id: UUID,
    now: datetime,
) -> set[UUID]:
    rows = list(
        (
            await session.execute(
                select(CareerReportProfileEvidence)
                .where(
                    CareerReportProfileEvidence.workspace_id == workspace_id,
                    CareerReportProfileEvidence.source_id == source_id,
                    CareerReportProfileEvidence.evidence_lost.is_(False),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    affected_reports: set[UUID] = set()
    for row in rows:
        affected_reports.add(row.report_id)
        row.evidence_lost = True
        row.evidence_lost_at = now
        row.quote = None
        row.char_start = None
        row.char_end = None
        row.page = None
        row.heading = None
        row.content_hash = None
    return affected_reports


async def _merge_override_to_target(
    session: AsyncSession,
    workspace_id: UUID,
    deleted_override: RequirementOverride,
    target_source_id: UUID,
    target_version_id: UUID,
    now: datetime,
) -> None:
    existing = (
        await session.execute(
            select(RequirementOverride).where(
                RequirementOverride.workspace_id == workspace_id,
                RequirementOverride.source_id == target_source_id,
                RequirementOverride.content_hash == deleted_override.content_hash,
                RequirementOverride.skill_id == deleted_override.skill_id,
                RequirementOverride.dictionary_rev == deleted_override.dictionary_rev,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            RequirementOverride(
                id=uuid4(),
                workspace_id=workspace_id,
                source_id=target_source_id,
                source_version_id=target_version_id,
                content_hash=deleted_override.content_hash,
                skill_id=deleted_override.skill_id,
                dictionary_rev=deleted_override.dictionary_rev,
                reviewer_value=deleted_override.reviewer_value,
                version=deleted_override.version,
                created_at=now,
                updated_at=now,
            )
        )
        return
    if existing.reviewer_value == deleted_override.reviewer_value:
        candidates = [existing, deleted_override]
        winner = max(
            candidates,
            key=lambda item: (item.version, item.updated_at, str(item.source_id)),
        )
        existing.version = winner.version
        existing.updated_at = max(existing.updated_at, now)
        return
    candidates = [existing, deleted_override]
    winner = max(
        candidates,
        key=lambda item: (item.updated_at, item.version, str(item.source_id)),
    )
    merged_version = max(existing.version, deleted_override.version) + 1
    existing.reviewer_value = winner.reviewer_value
    existing.version = merged_version
    existing.source_version_id = target_version_id
    existing.updated_at = now


async def scrub_career_reports_for_source(
    session: AsyncSession,
    workspace_id: UUID,
    source_id: UUID,
    now: datetime | None = None,
) -> dict[str, int]:
    lost_at = now or _now()
    deleted_versions = list(
        (
            await session.execute(
                select(CareerReportVersion)
                .where(
                    CareerReportVersion.workspace_id == workspace_id,
                    CareerReportVersion.source_id == source_id,
                )
                .order_by(CareerReportVersion.id.asc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    affected_document_ids = sorted({item.document_id for item in deleted_versions}, key=str)
    lost_document_ids: set[UUID] = set()
    lost_reports: set[UUID] = set()
    transferred = 0
    if affected_document_ids:
        group_versions = list(
            (
                await session.execute(
                    select(CareerReportVersion)
                    .where(CareerReportVersion.document_id.in_(affected_document_ids))
                    .order_by(CareerReportVersion.id.asc())
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        versions_by_document: dict[UUID, list[CareerReportVersion]] = {}
        for version in group_versions:
            versions_by_document.setdefault(version.document_id, []).append(version)
        for document_id in affected_document_ids:
            versions = versions_by_document.get(document_id, [])
            document = (
                await session.execute(
                    select(CareerReportDocument)
                    .where(CareerReportDocument.id == document_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if document is None:
                continue
            survivor = _resolve_survivor_representative(versions, source_id)
            for version in versions:
                if version.source_id == source_id and not version.evidence_lost:
                    version.evidence_lost = True
                    version.evidence_lost_at = lost_at
                    version.content_hash = None
                    version.representative = False
            if survivor is None:
                lost_document_ids.add(document.id)
                lost_reports.add(document.report_id)
                continue
            previous_rep = next(
                (item for item in versions if item.representative and not item.evidence_lost),
                None,
            )
            if document.evidence_lost:
                continue
            if previous_rep is None or previous_rep.source_id == source_id:
                await session.flush()
                await _promote_representative(
                    session,
                    workspace_id,
                    document,
                    versions,
                    survivor,
                    lost_at,
                )
    profile_reports = await _rescrub_profile_evidence(session, workspace_id, source_id, lost_at)
    lost_reports |= profile_reports

    deleted_overrides = list(
        (
            await session.execute(
                select(RequirementOverride)
                .where(
                    RequirementOverride.workspace_id == workspace_id,
                    RequirementOverride.source_id == source_id,
                )
                .order_by(RequirementOverride.id.asc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if deleted_overrides:
        live_docs = [
            document
            for document in (
                await session.execute(
                    select(CareerReportDocument).where(
                        CareerReportDocument.workspace_id == workspace_id,
                        CareerReportDocument.extraction_status == "validated",
                        CareerReportDocument.evidence_lost.is_(False),
                        CareerReportDocument.content_hash.in_(
                            [item.content_hash for item in deleted_overrides]
                        ),
                    )
                )
            )
            .scalars()
            .all()
            if document.id not in lost_document_ids
        ]
        targets_by_hash: dict[str, list[tuple[UUID, UUID]]] = {}
        for document in live_docs:
            if document.content_hash is None:
                continue
            targets_by_hash.setdefault(document.content_hash, []).append(
                (document.representative_source_id, document.representative_version_id)
            )
        for override in deleted_overrides:
            targets = sorted(
                set(targets_by_hash.get(override.content_hash, [])),
                key=lambda item: (str(item[0]), str(item[1])),
            )
            for target_source_id, target_version_id in targets:
                if target_source_id == source_id:
                    continue
                await _merge_override_to_target(
                    session,
                    workspace_id,
                    override,
                    target_source_id,
                    target_version_id,
                    lost_at,
                )
                transferred += 1
            await session.delete(override)
        await session.flush()
    lost_count = 0
    if lost_document_ids:
        lost_count = len(lost_document_ids)
        documents = list(
            (
                await session.execute(
                    select(CareerReportDocument)
                    .where(CareerReportDocument.id.in_(lost_document_ids))
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        for document in documents:
            document.extraction_status = "evidence_lost"
            document.evidence_lost = True
            document.evidence_lost_at = lost_at
            document.content_hash = None
            document.unrecognized_reason = None
            document.role = None
            document.employer = None
            document.work_mode = None
            document.language = None
            document.posted_at = None
            document.salary_min = None
            document.salary_max = None
            document.salary_currency = None
            document.role_source = None
            document.employer_source = None
            document.work_mode_source = None
            document.language_source = None
            document.posted_at_source = None
            document.salary_source = None
            document.updated_at = lost_at
        requirements = list(
            (
                await session.execute(
                    select(CareerReportRequirement)
                    .where(CareerReportRequirement.document_id.in_(lost_document_ids))
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        for requirement in requirements:
            if not requirement.evidence_lost:
                requirement.evidence_lost = True
                requirement.evidence_lost_at = lost_at
        evidence_rows = list(
            (
                await session.execute(
                    select(RequirementEvidence)
                    .where(
                        RequirementEvidence.document_id.in_(lost_document_ids),
                        RequirementEvidence.evidence_lost.is_(False),
                    )
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        for row in evidence_rows:
            row.evidence_lost = True
            row.evidence_lost_at = lost_at
            row.quote = None
            row.char_start = None
            row.char_end = None
            row.match_char_start = None
            row.match_char_end = None
            row.page = None
            row.heading = None
            row.content_hash = None
    if lost_reports:
        reports = list(
            (
                await session.execute(
                    select(CareerReport)
                    .where(CareerReport.id.in_(lost_reports))
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        for report in reports:
            report.evidence_lost = True
            report.evidence_lost_at = report.evidence_lost_at or lost_at
            report.updated_at = lost_at
    return {"lost_documents": lost_count, "transferred_overrides": transferred}


async def _promote_representative(
    session: AsyncSession,
    workspace_id: UUID,
    document: CareerReportDocument,
    versions: list[CareerReportVersion],
    survivor: CareerReportVersion,
    now: datetime,
) -> None:
    version_row = (
        await session.execute(
            select(SourceVersion).where(
                SourceVersion.workspace_id == workspace_id,
                SourceVersion.source_id == survivor.source_id,
                SourceVersion.id == survivor.source_version_id,
            )
        )
    ).scalar_one_or_none()
    content_text: str | None = None
    metadata: dict[str, Any] = {}
    page_map: dict[str, Any] = {}
    title = ""
    if version_row is not None:
        metadata = (
            dict(version_row.doc_metadata) if isinstance(version_row.doc_metadata, dict) else {}
        )
        page_map = dict(version_row.page_map) if isinstance(version_row.page_map, dict) else {}
        title = version_row.title
        content_value = (
            await session.execute(
                select(Content.normalized_text).where(
                    Content.workspace_id == workspace_id,
                    Content.content_hash == version_row.content_hash,
                )
            )
        ).scalar_one_or_none()
        if content_value is not None:
            content_text = str(content_value)
    extraction: VacancyExtraction | None = None
    if content_text is not None:
        try:
            facts = parse_vacancy_text(content_text)
            extraction = build_extraction(
                facts,
                title=title,
                metadata=metadata,
                source_text=content_text,
            ).extraction
        except (ValueError, ValidationError):
            extraction = None
    for version in versions:
        version.representative = version.id == survivor.id
    document.representative_source_id = survivor.source_id
    document.representative_version_id = survivor.source_version_id
    document.representative_revision = survivor.revision
    document.updated_at = now
    if extraction is not None:
        salary = extraction.salary
        document.role = extraction.role
        document.employer = extraction.employer
        document.work_mode = extraction.work_mode
        document.language = extraction.language
        document.posted_at = extraction.posted_at
        document.salary_min = salary.amount_min if salary is not None else None
        document.salary_max = salary.amount_max if salary is not None else None
        document.salary_currency = salary.currency if salary is not None else None
        document.role_source = extraction.role_source
        document.employer_source = extraction.employer_source
        document.work_mode_source = extraction.work_mode_source
        document.language_source = extraction.language_source
        document.posted_at_source = extraction.posted_at_source
        document.salary_source = extraction.salary_source
    else:
        document.role = None
        document.employer = None
        document.work_mode = None
        document.language = None
        document.posted_at = None
        document.salary_min = None
        document.salary_max = None
        document.salary_currency = None
        document.role_source = None
        document.employer_source = None
        document.work_mode_source = None
        document.language_source = None
        document.posted_at_source = None
        document.salary_source = None
    evidence_rows = list(
        (
            await session.execute(
                select(RequirementEvidence)
                .where(
                    RequirementEvidence.document_id == document.id,
                    RequirementEvidence.evidence_lost.is_(False),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if evidence_rows:
        await session.execute(text("SELECT set_config('scout.allow_evidence_repage', 'on', true)"))
        try:
            for row in evidence_rows:
                if row.char_start is None:
                    continue
                row.page = _resolve_page(page_map, row.char_start)
            await session.flush()
        finally:
            await session.execute(
                text("SELECT set_config('scout.allow_evidence_repage', 'off', true)")
            )


def escape_export_text(value: str) -> str:
    redacted = redact_contacts(value)
    escaped = html.escape(redacted, quote=True)
    collapsed = " ".join(escaped.split())
    for char in "\\`*_{}[]()#+-.!|>~:/&":
        collapsed = collapsed.replace(char, "\\" + char)
    return collapsed


def _format_share(share: float | None, n: int) -> str:
    if n <= 0 or share is None:
        return "n/a (N=0)" if n <= 0 else "n/a"
    return f"{share * 100:.1f}%"


def _format_filters(filters: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("direction", "languages", "work_modes", "posted_from", "posted_to"):
        value = filters.get(key)
        if value is None:
            parts.append(f"{key}: any")
        elif isinstance(value, list):
            parts.append(f"{key}: {', '.join(escape_export_text(str(item)) for item in value)}")
        else:
            parts.append(f"{key}: {escape_export_text(str(value))}")
    return "; ".join(parts)


async def get_career_export(
    session: AsyncSession,
    report_id: UUID,
    owner_id: UUID,
) -> str:
    async with consistent_read_transaction(session):
        return await _get_career_export(session, report_id, owner_id)


async def _get_career_export(
    session: AsyncSession,
    report_id: UUID,
    owner_id: UUID,
) -> str:
    report = (
        await session.execute(
            select(CareerReport).where(
                CareerReport.id == report_id,
                CareerReport.owner_id == owner_id,
            )
        )
    ).scalar_one_or_none()
    if report is None:
        raise ApiError(404, "report_not_found", "Resource not found", retryable=False)
    data = await _career_report_out(session, report)
    sample = data["sample"]
    n = int(sample["valid_unique_vacancies"])
    lines: list[str] = []
    lines.append("# Scout career report")
    lines.append("")
    report_date = report.created_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
    lines.append(f"- Report ID: `{report.id}`")
    lines.append(f"- Report date (UTC): {report_date}")
    lines.append(f"- Workspace ID: `{report.workspace_id}`")
    lines.append(f"- Dictionary revision: {escape_export_text(str(report.dictionary_rev))}")
    lines.append(f"- Extractor revision: {escape_export_text(str(report.extractor_rev))}")
    lines.append(f"- Schema revision: {escape_export_text(str(report.schema_rev))}")
    if report.evidence_lost:
        lost_at = (
            report.evidence_lost_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
            if report.evidence_lost_at is not None
            else "unknown"
        )
        lines.append(f"- Evidence lost marker: {lost_at}")
    lines.append("")
    lines.append("## Filters")
    lines.append("")
    lines.append(_format_filters(report.filters))
    lines.append("")
    lines.append("## Corpus snapshot")
    lines.append("")
    lines.append(f"- Matched sources before dedup: {sample['matched_sources']}")
    lines.append(f"- Matched unique documents after dedup: {sample['matched_unique_documents']}")
    lines.append(f"- Duplicates removed: {sample['duplicates_removed']}")
    lines.append(f"- Valid unique vacancies (N): {n}")
    lines.append(f"- Unrecognized unique documents: {sample['unrecognized_unique_documents']}")
    lines.append(f"- Lost unique vacancies: {sample['lost_unique_vacancies']}")
    lines.append(
        "- Scope: shares describe only this selected synthetic or personal sample, "
        "not the whole labor market."
    )
    if n < 10:
        lines.append(
            f"- Small-sample warning: N={n}; interpret absolute counts, not market shares."
        )
    lines.append("")
    lines.append("## Fixed versions")
    lines.append("")
    if data["versions"]:
        for item in data["versions"]:
            marker = "representative" if item["representative"] else "duplicate"
            lost_marker = ", evidence lost" if item["evidence_lost"] else ""
            lines.append(
                f"- source `{item['source_id']}` version `{item['version_id']}` "
                f"revision {item['revision']} ({marker}{lost_marker})"
            )
    else:
        lines.append("- None.")
    lines.append("")
    lines.append("## Matrix")
    lines.append("")
    lines.append(
        "| Skill | Required | Preferred | Ambiguous | Alternatives | Unresolved | "
        "Conflicts | Required share | Preferred share | Ambiguous share | Profile |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for skill in data["skills"]:
        label = escape_export_text(str(skill["skill_label"]))
        required_share = _format_share(skill["required_share"], n)
        preferred_share = _format_share(skill["preferred_share"], n)
        ambiguous_share = _format_share(skill["ambiguous_share"], n)
        lines.append(
            f"| {label} | {skill['required_count']} | {skill['preferred_count']} | "
            f"{skill['ambiguous_count']} | {skill['alternative_count']} | "
            f"{skill['unresolved_count']} | {skill['conflict_count']} | "
            f"{required_share} | {preferred_share} | {ambiguous_share} | "
            f"{skill['profile_status']} |"
        )
    if not data["skills"]:
        lines.append("| n/a | 0 | 0 | 0 | 0 | 0 | 0 | n/a (N=0) | n/a (N=0) | n/a (N=0) | n/a |")
    lines.append("")
    lines.append("## Learning focus criteria")
    lines.append("")
    if data["recommendations"]:
        for item in data["recommendations"]:
            criteria = item["criteria"]
            lines.append(
                f"- {escape_export_text(str(item['skill_label']))}: required "
                f"{criteria['required_count']}/{criteria['sample_n']}, preferred "
                f"{criteria['preferred_count']}, ambiguous {criteria['ambiguous_count']}, "
                f"profile {criteria['profile_status']}, learning-only "
                f"{criteria['learning_only_count']}, conflicts {criteria['conflict_count']}"
            )
    else:
        lines.append("- None in this sample.")
    lines.append("")
    lines.append("## Alternatives")
    lines.append("")
    if data["alternative_groups"]:
        for group in data["alternative_groups"]:
            skill_text = ", ".join(
                escape_export_text(str(item["skill_label"])) for item in group["skills"]
            )
            lines.append(
                f"- Group `{group['group_id']}` (version `{group['version_id']}`, "
                f"chars {group['evidence'][0]['char_start']}-{group['evidence'][0]['char_end']}, "
                f"{group['priority']}): {skill_text}"
            )
            for item in group["evidence"]:
                if item["evidence_lost"] or item["quote"] is None:
                    lines.append("- Evidence lost for one alternative mention.")
                else:
                    lines.append(
                        f"  - `{group['version_id']}` chars "
                        f"{item['char_start']}-{item['char_end']}, "
                        f"page {item['page']}: {escape_export_text(str(item['quote']))}"
                    )
    else:
        lines.append("- None.")
    lines.append("")
    lines.append("## Conflicts")
    lines.append("")
    if data["conflicts"]:
        for conflict in data["conflicts"]:
            priorities = ", ".join(str(value) for value in conflict["conflict_priorities"])
            lines.append(
                f"- {escape_export_text(str(conflict['skill_label']))} in version "
                f"`{conflict['version_id']}`: priorities {priorities}; effective "
                f"{conflict['effective_priority'] or 'none'}, "
                f"expected_version {conflict['expected_version']}"
            )
            for item in conflict["evidence"]:
                if item["evidence_lost"] or item["quote"] is None:
                    lines.append("- Evidence lost.")
                else:
                    lines.append(
                        f"  - chars {item['char_start']}-{item['char_end']}, page "
                        f"{item['page']}, {item['priority']}: "
                        f"{escape_export_text(str(item['quote']))}"
                    )
    else:
        lines.append("- None.")
    lines.append("")
    lines.append("## Profile evidence")
    lines.append("")
    any_profile = False
    for skill in data["skills"]:
        evidence_list = skill["profile_evidence"]
        if not evidence_list:
            continue
        any_profile = True
        lines.append(f"### {escape_export_text(str(skill['skill_label']))}")
        for item in evidence_list:
            title = item.get("source_title") or ""
            title_text = escape_export_text(str(title)) if title else "untitled"
            if item["evidence_lost"] or item["quote"] is None:
                lines.append(
                    f"- {item['classification']}: evidence lost "
                    f"(source kind {item['source_kind']})."
                )
            else:
                lines.append(
                    f"- {item['classification']} "
                    f"({item['source_kind']}, {title_text}, version "
                    f"`{item['version_id']}`, chars {item['char_start']}-{item['char_end']}, "
                    f"page {item['page']}): {escape_export_text(str(item['quote']))}"
                )
    if not any_profile:
        lines.append("- None.")
    lines.append("")
    lines.append("## Unresolved checks")
    lines.append("")
    if data["unrecognized_documents"]:
        for doc in data["unrecognized_documents"]:
            lines.append(
                f"- Unrecognized document version `{doc['version_id']}` (reason {doc['reason']})."
            )
    if sample["lost_unique_vacancies"]:
        lines.append(f"- Lost unique documents: {sample['lost_unique_vacancies']}.")
    if data["conflicts"]:
        lines.append(f"- Priority conflicts: {len(data['conflicts'])}.")
    unresolved_skills = sum(int(item["unresolved_count"]) for item in data["skills"])
    review_required_mentions = sum(
        int(item.get("review_required_mentions", 0)) for item in data["skills"]
    )
    ambiguous_skills = sum(int(item["ambiguous_count"]) for item in data["skills"])
    if unresolved_skills:
        lines.append(f"- Review-required requirement rows: {unresolved_skills}.")
    if review_required_mentions:
        lines.append(
            f"- Review-required requirement mentions (not counted): {review_required_mentions}."
        )
    if ambiguous_skills:
        lines.append(f"- Ambiguous requirements counted separately: {ambiguous_skills}.")
    if (
        not data["unrecognized_documents"]
        and not sample["lost_unique_vacancies"]
        and not data["conflicts"]
        and unresolved_skills == 0
        and review_required_mentions == 0
        and ambiguous_skills == 0
    ):
        lines.append("- None.")
    lines.append("")
    lines.append("## Citation index")
    lines.append("")
    citation_rows = (
        await session.execute(
            select(
                CareerReportRequirement.skill_id,
                CareerReportVersion.source_version_id,
                RequirementEvidence.char_start,
                RequirementEvidence.char_end,
                RequirementEvidence.page,
                RequirementEvidence.quote,
            )
            .join(
                CareerReportRequirement,
                and_(
                    CareerReportRequirement.id == RequirementEvidence.requirement_id,
                    CareerReportRequirement.report_id == RequirementEvidence.report_id,
                    CareerReportRequirement.workspace_id == RequirementEvidence.workspace_id,
                ),
            )
            .join(
                CareerReportVersion,
                and_(
                    CareerReportVersion.document_id == RequirementEvidence.document_id,
                    CareerReportVersion.report_id == RequirementEvidence.report_id,
                    CareerReportVersion.workspace_id == RequirementEvidence.workspace_id,
                    CareerReportVersion.representative.is_(True),
                    CareerReportVersion.evidence_lost.is_(False),
                ),
            )
            .where(
                RequirementEvidence.report_id == report.id,
                RequirementEvidence.workspace_id == report.workspace_id,
                RequirementEvidence.evidence_lost.is_(False),
            )
            .order_by(
                CareerReportRequirement.skill_id.asc(),
                CareerReportVersion.source_version_id.asc(),
                RequirementEvidence.char_start.asc(),
            )
        )
    ).all()
    if citation_rows:
        for skill_id, version_id, char_start, char_end, page, quote in citation_rows:
            quote_text = escape_export_text(str(quote)) if quote is not None else "[evidence lost]"
            lines.append(
                f"- {escape_export_text(str(skill_id))} | version `{version_id}` | "
                f"chars {char_start}-{char_end} | page {page if page is not None else 'n/a'} | "
                f"quote: {quote_text}"
            )
    else:
        lines.append("- None.")
    lines.append("")
    return "\n".join(lines)
