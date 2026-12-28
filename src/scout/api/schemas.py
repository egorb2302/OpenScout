from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from scout.corpus.fixtures import FixtureCitation, FixtureClaim
from scout.corpus.generator import DocumentKind
from scout.corpus.text import normalize_text
from scout.limits import (
    DEFAULT_QUESTION_TOP_K,
    DEFAULT_SEARCH_LIMIT,
    MAX_METADATA_BYTES,
    MAX_NORMALIZED_CONTENT_CHARS,
    MAX_QUESTION_CHARS,
    MAX_QUESTION_SOURCE_IDS,
    MAX_QUESTION_TOP_K,
    MAX_RAW_CONTENT_CHARS,
    MAX_SEARCH_LIMIT,
    MAX_SOURCE_URI_CHARS,
    MAX_TITLE_CHARS,
    MAX_WORKSPACE_TITLE_CHARS,
    ensure_text_clean,
    validate_metadata_value,
)

Mode = Literal["demo", "live"]
SearchStrategy = Literal["vector", "lexical", "hybrid"]
RerankerName = Literal["none", "local-coverage-v1"]
Integrity = Literal["ok", "empty", "mismatch"]
CareerLanguage = Literal["en", "ru", "unspecified"]
CareerWorkMode = Literal["remote", "hybrid", "onsite", "unspecified"]
CareerPriority = Literal["required", "preferred", "ambiguous"]
CareerLevel = Literal["basic", "working", "strong", "unspecified"]
CareerProfileClassification = Literal[
    "resume_experience",
    "project_practice",
    "learning_only",
    "negative",
    "intention",
    "unclassified",
]


def _format_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


UtcDateTime = Annotated[datetime, PlainSerializer(_format_utc, return_type=str)]


def _validate_title(value: str) -> str:
    ensure_text_clean(value)
    stripped = value.strip()
    if not stripped or len(stripped) > MAX_TITLE_CHARS:
        raise ValueError("Title is outside the allowed range")
    return stripped


def _validate_content(value: str) -> str:
    ensure_text_clean(value)
    normalized = normalize_text(value)
    if not normalized or len(normalized) > MAX_NORMALIZED_CONTENT_CHARS:
        raise ValueError("Content length is outside the allowed range")
    return value


def _validate_source_uri(value: str | None) -> str | None:
    if value is None:
        return None
    ensure_text_clean(value)
    stripped = value.strip()
    if not stripped or len(stripped) > MAX_SOURCE_URI_CHARS:
        raise ValueError("Source URI is outside the allowed range")
    return stripped


class DocumentOut(BaseModel):
    id: UUID
    source_id: UUID
    slug: str
    kind: DocumentKind
    revision: int
    title: str
    content: str
    content_hash: str
    metadata: dict[str, Any]
    corpus_revision: str
    synthetic: bool = True
    origin: Literal["synthetic"] = "synthetic"


class CorpusCountsOut(BaseModel):
    total: int
    sources: int
    content_hashes: int
    by_kind: dict[str, int]


class CorpusSummaryOut(BaseModel):
    corpus_revision: str
    synthetic: Literal[True] = True
    origin: Literal["synthetic"] = "synthetic"
    seeded: bool
    integrity: Integrity
    counts: CorpusCountsOut
    expected_digest: str
    actual_digest: str | None


class PaginationOut(BaseModel):
    limit: int
    offset: int
    total: int


class CorpusListOut(CorpusSummaryOut):
    items: list[DocumentOut]
    pagination: PaginationOut


class RuntimeOut(BaseModel):
    active_demo_pulls: int
    pull_started_count: int


class MetaOut(BaseModel):
    mode: Mode
    spec_revision: str
    corpus_revision: str
    demo_available: bool
    live_available: Literal[False] = False
    model_available: Literal[False] = False
    corpus: CorpusSummaryOut
    runtime: RuntimeOut


class LiveOut(BaseModel):
    status: Literal["live"] = "live"
    mode: Mode


class ReadyOut(BaseModel):
    status: Literal["ready"] = "ready"
    mode: Mode
    checks: dict[str, str]


class PullOut(BaseModel):
    synthetic: Literal[True] = True
    origin: Literal["synthetic"] = "synthetic"
    corpus_revision: str
    source_id: UUID
    version_id: UUID
    revision: int
    content_hash: str
    delay_ms: int
    elapsed_ms: float
    unchanged: bool


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    space_id: None = None

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        if not normalize_text(value).strip():
            raise ValueError("Question must not be blank")
        return value


class AskOut(BaseModel):
    synthetic: Literal[True] = True
    simulated: Literal[True] = True
    origin: Literal["prerecorded"] = "prerecorded"
    model_usage: None = None
    fixture_revision: str
    corpus_revision: str
    fixture_id: str
    outcome: str
    answer: str
    claims: list[FixtureClaim]
    citations: list[FixtureCitation]
    missing_evidence: list[str]


class WorkspaceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=MAX_WORKSPACE_TITLE_CHARS)
    template: Literal["career_intelligence", "custom"] = "career_intelligence"

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        ensure_text_clean(value)
        stripped = value.strip()
        if not stripped or len(stripped) > MAX_WORKSPACE_TITLE_CHARS:
            raise ValueError("Title is outside the allowed range")
        return stripped


class WorkspaceOut(BaseModel):
    id: UUID
    title: str
    template: str
    created_at: UtcDateTime
    updated_at: UtcDateTime


class WorkspaceListOut(BaseModel):
    items: list[WorkspaceOut]
    pagination: PaginationOut


class VersionOut(BaseModel):
    id: UUID
    source_id: UUID
    revision: int
    title: str
    content_hash: str
    parser_rev: str
    metadata: dict[str, Any]
    corpus_revision: str | None
    synthetic: bool
    origin: str
    page_count: int = 0
    page_map: dict[str, Any] = Field(
        default_factory=lambda: {
            "schema": "scout-page-map-v1",
            "page_count": 0,
            "pages": [],
        }
    )
    created_at: UtcDateTime


class JobOut(BaseModel):
    job_id: UUID
    source_id: UUID
    operation: str
    stage: str
    error_code: str | None
    reason: str | None
    retryable: bool
    attempt: int
    max_attempts: int
    page_count: int | None
    result_version_id: UUID | None
    lease_until: UtcDateTime | None
    created_at: UtcDateTime
    updated_at: UtcDateTime
    completed_at: UtcDateTime | None


class SourceOut(BaseModel):
    id: UUID
    workspace_id: UUID
    kind: DocumentKind
    title: str | None
    source_uri: str | None
    slug: str | None
    excluded: bool
    archived_at: UtcDateTime | None
    deleted_at: UtcDateTime | None
    current_version_id: UUID | None
    current_version: VersionOut | None
    latest_job: JobOut | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class SourceDetailOut(SourceOut):
    current_content: str | None
    versions: list[VersionOut]
    versions_total: int


class SourceListOut(BaseModel):
    items: list[SourceOut]
    pagination: PaginationOut


class SourceImportTextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: DocumentKind
    title: str = Field(min_length=1, max_length=MAX_TITLE_CHARS)
    content: str = Field(min_length=1, max_length=MAX_RAW_CONTENT_CHARS)
    source_uri: str | None = Field(default=None, max_length=MAX_SOURCE_URI_CHARS)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _validate_title(value)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        return _validate_content(value)

    @field_validator("source_uri")
    @classmethod
    def validate_uri(cls, value: str | None) -> str | None:
        return _validate_source_uri(value)

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        return validate_metadata_value(value)

    def normalized_content(self) -> str:
        return normalize_text(self.content)


class VersionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=MAX_RAW_CONTENT_CHARS)
    title: str | None = Field(default=None, max_length=MAX_TITLE_CHARS)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        return _validate_content(value)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_title(value)

    def normalized_content(self) -> str:
        return normalize_text(self.content)


class SourcePatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=MAX_TITLE_CHARS)
    source_uri: str | None = Field(default=None, max_length=MAX_SOURCE_URI_CHARS)
    excluded: bool | None = None
    archived: bool | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> "SourcePatchRequest":
        fields = self.model_fields_set
        if not fields:
            raise ValueError("At least one field is required")
        if "title" in fields:
            if self.title is None:
                raise ValueError("Title cannot be null")
            self.title = _validate_title(self.title)
        if "source_uri" in fields:
            self.source_uri = _validate_source_uri(self.source_uri)
        for field_name in ("excluded", "archived"):
            if field_name in fields and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class DeleteOut(BaseModel):
    source_id: UUID
    deleted_at: UtcDateTime
    already_deleted: bool
    purged_versions: int
    purged_contents: int


class WorkspaceDeleteOut(BaseModel):
    workspace_id: UUID
    deleted_at: UtcDateTime
    purged_sources: int
    purged_versions: int
    purged_contents: int
    purged_question_runs: int
    purged_career_reports: int


class DedupGroupOut(BaseModel):
    kind: DocumentKind
    content_hash: str
    source_count: int
    source_ids: list[UUID]
    source_ids_truncated: bool


class DedupOut(BaseModel):
    workspace_id: UUID
    active_sources: int
    active_versions: int
    unique_allowed_content_hashes: int
    unique_allowed_vacancy_contents: int
    duplicate_groups_total: int
    duplicate_groups: list[DedupGroupOut]
    pagination: PaginationOut


class DedupGroupSourcesOut(BaseModel):
    kind: DocumentKind
    content_hash: str
    total: int
    items: list[UUID]
    pagination: PaginationOut


class ReindexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    embedding_model: str | None = None
    dimension: int | None = None
    metric: str | None = None
    tokenizer_id: str | None = None
    chunker_revision: str | None = None
    max_tokens: int | None = None
    overlap_tokens: int | None = None
    activate_on_ready: bool | None = None


class IndexGenerationOut(BaseModel):
    generation_id: UUID
    source_id: UUID
    source_version_id: UUID
    index_config_id: str
    embedding_model: str
    dimension: int
    metric: str
    tokenizer_id: str
    chunker_revision: str
    max_tokens: int
    overlap_tokens: int
    normalization: str
    stage: str
    error_code: str | None
    reason: str | None
    retryable: bool
    attempt: int
    max_attempts: int
    chunk_count: int
    embedding_count: int
    is_active: bool
    lease_until: UtcDateTime | None
    created_at: UtcDateTime
    updated_at: UtcDateTime
    completed_at: UtcDateTime | None


class IndexGenerationListOut(BaseModel):
    items: list[IndexGenerationOut]
    pagination: PaginationOut


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: StrictStr = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    source_ids: list[UUID] | None = None
    kinds: list[DocumentKind] | None = None
    limit: StrictInt = Field(default=DEFAULT_SEARCH_LIMIT, ge=1, le=MAX_SEARCH_LIMIT)
    strategy: SearchStrategy = "hybrid"
    reranker: RerankerName = "none"

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        ensure_text_clean(value)
        if not value.strip():
            raise ValueError("Query must not be blank")
        return value

    @field_validator("source_ids")
    @classmethod
    def validate_source_ids(cls, value: list[UUID] | None) -> list[UUID] | None:
        if value is None:
            return None
        if not 1 <= len(value) <= MAX_QUESTION_SOURCE_IDS:
            raise ValueError("Invalid source_ids length")
        if len(set(value)) != len(value):
            raise ValueError("Duplicate source_ids")
        return value

    @field_validator("kinds")
    @classmethod
    def validate_kinds(cls, value: list[DocumentKind] | None) -> list[DocumentKind] | None:
        if value is None:
            return None
        if not 1 <= len(value) <= 5 or len(set(value)) != len(value):
            raise ValueError("Invalid kinds")
        return value


class QuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: StrictStr = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    source_ids: list[UUID] | None = None
    kinds: list[DocumentKind] | None = None
    top_k: StrictInt = Field(default=DEFAULT_QUESTION_TOP_K, ge=1, le=MAX_QUESTION_TOP_K)
    strategy: SearchStrategy = "hybrid"
    reranker: RerankerName = "none"

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        ensure_text_clean(value)
        if not value.strip():
            raise ValueError("Question must not be blank")
        return value

    @field_validator("source_ids")
    @classmethod
    def validate_source_ids(cls, value: list[UUID] | None) -> list[UUID] | None:
        if value is None:
            return None
        if not 1 <= len(value) <= MAX_QUESTION_SOURCE_IDS:
            raise ValueError("Invalid source_ids length")
        if len(set(value)) != len(value):
            raise ValueError("Duplicate source_ids")
        return value

    @field_validator("kinds")
    @classmethod
    def validate_kinds(cls, value: list[DocumentKind] | None) -> list[DocumentKind] | None:
        if value is None:
            return None
        if not 1 <= len(value) <= 5 or len(set(value)) != len(value):
            raise ValueError("Invalid kinds")
        return value


class VectorSpaceOut(BaseModel):
    embedding_model: str
    dimension: int
    metric: str
    normalization: str


class SkippedOut(BaseModel):
    deleted: int = 0
    archived: int = 0
    excluded: int = 0
    no_current_version: int = 0
    unindexed: int = 0
    unsupported_model: int = 0
    incompatible_generation: int = 0
    oversized_passage: int = 0
    authorization_dropped: int = 0
    context_budget: int = 0


class CoverageOut(BaseModel):
    matched_sources: int
    allowed_sources: int
    searchable_sources: int
    candidate_count: int
    selected_passages: int
    context_tokens: int
    skipped: SkippedOut
    corpus_revision: str


class SearchCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: StrictStr = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    source_ids: list[UUID] | None = None
    kinds: list[DocumentKind] | None = None
    limit: StrictInt = Field(default=10, ge=1, le=10)

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        ensure_text_clean(value)
        if not value.strip():
            raise ValueError("Query must not be blank")
        return value

    @field_validator("source_ids")
    @classmethod
    def validate_source_ids(cls, value: list[UUID] | None) -> list[UUID] | None:
        if value is None:
            return None
        if not 1 <= len(value) <= MAX_QUESTION_SOURCE_IDS:
            raise ValueError("Invalid source_ids length")
        if len(set(value)) != len(value):
            raise ValueError("Duplicate source_ids")
        return value

    @field_validator("kinds")
    @classmethod
    def validate_kinds(cls, value: list[DocumentKind] | None) -> list[DocumentKind] | None:
        if value is None:
            return None
        if not 1 <= len(value) <= 5 or len(set(value)) != len(value):
            raise ValueError("Invalid kinds")
        return value


class RetrievalConfigOut(BaseModel):
    mode: str
    embedding_model: str | None = None
    dimension: int | None = None
    metric: str | None = None
    normalization: str | None = None
    limit: int | None = None
    candidate_limit: int | None = None
    selected_passages: int | None = None
    context_tokens: int | None = None
    selected_chunk_ids: list[UUID] | None = None
    context_max_tokens: int | None = None
    max_passages: int | None = None
    top_k: int | None = None
    prompt_revision: str | None = None
    schema_revision: str | None = None
    strategy: str | None = None
    reranker: str | None = None
    lexical_config: dict[str, Any] | None = None
    fusion: dict[str, Any] | None = None
    reranker_config: dict[str, Any] | None = None
    counts: dict[str, Any] | None = None
    base_pool_limit: int | None = None
    fused_candidate_limit: int | None = None


class SearchCandidateOut(BaseModel):
    chunk_id: UUID
    source_id: UUID
    version_id: UUID
    generation_id: UUID
    index_config_id: str
    kind: str
    source_title: str
    revision: int
    position: int
    heading: str | None
    page: int | None
    char_start: int
    char_end: int
    token_count: int
    quote: str | None
    quote_omitted: bool
    content_hash: str
    score: float
    rank: int
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class SearchOut(BaseModel):
    workspace_id: UUID
    query: str
    filters: dict[str, Any]
    vector_space: VectorSpaceOut | None
    retrieval_config: RetrievalConfigOut
    strategy: SearchStrategy
    reranker: RerankerName
    candidates: list[SearchCandidateOut]
    coverage: CoverageOut
    corpus_revision: str
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class SearchStrategyOut(BaseModel):
    mode: str
    retrieval_config: RetrievalConfigOut
    pool_count: int
    candidate_count: int
    returned_count: int
    candidates: list[SearchCandidateOut]


class SearchCompareOut(BaseModel):
    workspace_id: UUID
    query: str
    filters: dict[str, Any]
    vector_space: VectorSpaceOut | None
    corpus_revision: str
    coverage: CoverageOut
    limit: int
    strategies: dict[str, SearchStrategyOut]
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class UsageOut(BaseModel):
    provider: str
    model_id: str
    prompt_revision: str
    schema_revision: str
    latency_ms: float
    input_tokens: int | None
    output_tokens: int | None
    cost_estimate: float | None
    outcome: str


class RunCallOut(BaseModel):
    call_index: int
    kind: str
    status: str
    outcome: str | None
    error_code: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_estimate: float | None
    reserved_cost_usd: float | None
    latency_ms: float | None
    validation_errors: list[str]


class ClaimOut(BaseModel):
    claim_id: UUID
    position: int
    text: str | None
    status: str
    citation_ids: list[UUID]
    evidence_lost: bool


class CitationOut(BaseModel):
    citation_id: UUID
    chunk_id: UUID
    source_id: UUID
    version_id: UUID
    revision: int
    kind: str
    quote: str | None
    char_start: int | None
    char_end: int | None
    page: int | None
    heading: str | None
    content_hash: str | None
    evidence_lost: bool


class VerificationOut(BaseModel):
    status: str
    citations_live: int
    citations_lost: int
    semantic_entailment: Literal["not_evaluated"] = "not_evaluated"


class QuestionRunListItemOut(BaseModel):
    run_id: UUID
    workspace_id: UUID
    status: str
    outcome: str | None
    evidence_lost: bool
    error_code: str | None
    reason: str | None
    retryable: bool
    provider: str
    simulated: bool
    model_id: str
    question: str
    filters: dict[str, Any]
    top_k: int
    strategy: SearchStrategy
    reranker: RerankerName
    corpus_revision: str | None
    usage: UsageOut | None
    coverage: CoverageOut
    model_call_count: int
    validation_attempts: int
    verification: VerificationOut
    created_at: UtcDateTime
    updated_at: UtcDateTime
    completed_at: UtcDateTime | None


class QuestionRunListOut(BaseModel):
    items: list[QuestionRunListItemOut]
    pagination: PaginationOut


class QuestionRunOut(BaseModel):
    run_id: UUID
    workspace_id: UUID
    status: str
    outcome: str | None
    evidence_lost: bool
    error_code: str | None
    reason: str | None
    retryable: bool
    attempt: int
    max_attempts: int
    provider: str
    simulated: bool
    model_id: str
    question: str
    filters: dict[str, Any]
    top_k: int
    strategy: SearchStrategy
    reranker: RerankerName
    retrieval_config: RetrievalConfigOut
    corpus_revision: str | None
    candidate_ids: list[dict[str, Any]]
    coverage: CoverageOut
    usage: UsageOut | None
    claims: list[ClaimOut]
    citations: list[CitationOut]
    missing_evidence: list[str]
    error_details: list[str]
    model_call_count: int
    validation_attempts: int
    calls: list[RunCallOut]
    verification: VerificationOut
    created_at: UtcDateTime
    updated_at: UtcDateTime
    completed_at: UtcDateTime | None


class PassageChunkOut(BaseModel):
    chunk_id: UUID
    position: int
    heading: str | None
    page: int | None
    char_start: int
    char_end: int
    token_count: int
    quote: str | None
    quote_omitted: bool
    content_hash: str


class PassageNeighborsOut(BaseModel):
    before: PassageChunkOut | None
    after: PassageChunkOut | None


class PassageOut(BaseModel):
    version_id: UUID
    source_id: UUID
    workspace_id: UUID
    kind: str
    source_title: str
    revision: int
    version_title: str
    parser_rev: str
    content_hash: str
    chunk: PassageChunkOut
    neighbors: PassageNeighborsOut


class CareerReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direction: StrictStr | None = Field(default=None, max_length=200)
    languages: list[CareerLanguage] | None = None
    work_modes: list[CareerWorkMode] | None = None
    posted_from: date | None = None
    posted_to: date | None = None

    @field_validator("direction")
    @classmethod
    def validate_direction(cls, value: str | None) -> str | None:
        if value is None:
            return None
        ensure_text_clean(value)
        stripped = value.strip()
        if not stripped or len(stripped) > 200:
            raise ValueError("Direction is outside the allowed range")
        return stripped

    @field_validator("languages")
    @classmethod
    def validate_languages(cls, value: list[CareerLanguage] | None) -> list[CareerLanguage] | None:
        if value is None:
            return None
        if not 1 <= len(value) <= 3 or len(set(value)) != len(value):
            raise ValueError("Invalid languages")
        return value

    @field_validator("work_modes")
    @classmethod
    def validate_work_modes(cls, value: list[CareerWorkMode] | None) -> list[CareerWorkMode] | None:
        if value is None:
            return None
        if not 1 <= len(value) <= 4 or len(set(value)) != len(value):
            raise ValueError("Invalid work_modes")
        return value

    @model_validator(mode="after")
    def validate_dates(self) -> "CareerReportRequest":
        if (
            self.posted_from is not None
            and self.posted_to is not None
            and self.posted_from > self.posted_to
        ):
            raise ValueError("posted_from must not be after posted_to")
        return self


class SalaryOut(BaseModel):
    amount_min: int | None
    amount_max: int | None
    currency: str | None


class CareerReportVersionOut(BaseModel):
    source_id: UUID
    version_id: UUID
    revision: int
    content_hash: str | None
    representative: bool
    evidence_lost: bool


class UnrecognizedDocumentOut(BaseModel):
    document_id: UUID
    source_id: UUID
    version_id: UUID
    revision: int
    reason: str | None
    role: str | None
    employer: str | None


class RequirementEvidenceOut(BaseModel):
    evidence_id: UUID
    quote: str | None
    char_start: int | None
    char_end: int | None
    match_char_start: int | None
    match_char_end: int | None
    page: int | None
    heading: str | None
    content_hash: str | None
    priority: str
    level: str
    group_id: UUID | None
    alternative_index: int | None
    review_required: bool
    evidence_lost: bool


class ProfileEvidenceOut(BaseModel):
    evidence_id: UUID
    source_id: UUID
    version_id: UUID
    source_title: str | None
    source_kind: str
    classification: str
    quote: str | None
    char_start: int | None
    char_end: int | None
    page: int | None
    heading: str | None
    content_hash: str | None
    evidence_lost: bool


class SkillMatrixOut(BaseModel):
    skill_id: str
    skill_label: str
    dictionary_rev: str
    required_count: int
    preferred_count: int
    ambiguous_count: int
    alternative_count: int
    unresolved_count: int
    conflict_count: int
    required_share: float | None
    preferred_share: float | None
    ambiguous_share: float | None
    profile_status: str
    profile_evidence_count: int
    learning_only_count: int
    review_required_mentions: int = 0
    profile_evidence: list[ProfileEvidenceOut]


class RecommendationCriteriaOut(BaseModel):
    required_count: int
    required_share: float | None
    preferred_count: int
    ambiguous_count: int
    sample_n: int
    profile_status: str
    learning_only_count: int
    conflict_count: int


class RecommendationOut(BaseModel):
    skill_id: str
    skill_label: str
    criteria: RecommendationCriteriaOut


class CareerSampleOut(BaseModel):
    matched_sources: int
    matched_unique_documents: int
    duplicates_removed: int
    valid_unique_vacancies: int
    unrecognized_unique_documents: int
    lost_unique_vacancies: int
    snapshot_valid_unique_vacancies: int
    snapshot_unrecognized_unique_documents: int


class AlternativeSkillOut(BaseModel):
    skill_id: str
    skill_label: str


class AlternativeGroupOut(BaseModel):
    group_id: UUID
    source_id: UUID
    version_id: UUID
    revision: int
    priority: str
    skills: list[AlternativeSkillOut]
    evidence: list[RequirementEvidenceOut]


class ConflictOut(BaseModel):
    requirement_id: UUID
    source_id: UUID
    version_id: UUID
    revision: int
    skill_id: str
    skill_label: str
    extracted_priority: str | None
    effective_priority: str | None
    reviewer_value: str | None
    expected_version: int
    conflict_priorities: list[str]
    evidence: list[RequirementEvidenceOut]


class CareerReportOut(BaseModel):
    report_id: UUID
    workspace_id: UUID
    created_at: UtcDateTime
    updated_at: UtcDateTime
    filters: dict[str, Any]
    dictionary_rev: str
    extractor_rev: str
    schema_rev: str
    profile_search_config: dict[str, Any]
    evidence_lost: bool
    evidence_lost_at: UtcDateTime | None
    sample: CareerSampleOut
    versions: list[CareerReportVersionOut]
    unrecognized_documents: list[UnrecognizedDocumentOut]
    skills: list[SkillMatrixOut]
    alternative_groups: list[AlternativeGroupOut]
    conflicts: list[ConflictOut]
    recommendations: list[RecommendationOut]


class CareerReportListItemOut(BaseModel):
    report_id: UUID
    workspace_id: UUID
    created_at: UtcDateTime
    updated_at: UtcDateTime
    filters: dict[str, Any]
    dictionary_rev: str
    extractor_rev: str
    schema_rev: str
    evidence_lost: bool
    evidence_lost_at: UtcDateTime | None
    matched_sources: int
    matched_unique_documents: int
    duplicates_removed: int
    valid_unique_vacancies: int
    unrecognized_unique_documents: int


class CareerReportListOut(BaseModel):
    items: list[CareerReportListItemOut]
    pagination: PaginationOut


class RequirementOut(BaseModel):
    requirement_id: UUID
    report_id: UUID
    source_id: UUID
    version_id: UUID
    revision: int
    skill_id: str
    skill_label: str
    dictionary_rev: str
    extracted_priority: str | None
    extracted_level: str
    effective_priority: str | None
    priority_conflict: bool
    conflict_priorities: list[str]
    alternative_only: bool
    review_required: bool
    reviewer_value: str | None
    expected_version: int
    applied_override_version: int | None
    latest_override_version: int | None
    latest_reviewer_value: str | None
    override_outdated: bool
    evidence_lost: bool
    role: str | None
    employer: str | None
    work_mode: str | None
    language: str | None
    posted_at: date | None
    salary: SalaryOut | None
    evidence: list[RequirementEvidenceOut]


class RequirementPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_value: CareerPriority
    expected_version: StrictInt = Field(ge=1)
    expected_global_version: StrictInt | None = Field(default=..., ge=1)


class SkillDetailOut(BaseModel):
    report_id: UUID
    workspace_id: UUID
    created_at: UtcDateTime
    skill: SkillMatrixOut
    vacancies: list[RequirementOut]
    pagination: PaginationOut
    alternative_groups: list[AlternativeGroupOut]


__all__ = [
    "SearchRequest",
    "QuestionRequest",
    "SearchOut",
    "SearchCandidateOut",
    "QuestionRunOut",
    "QuestionRunListOut",
    "QuestionRunListItemOut",
    "PassageOut",
    "UsageOut",
    "ClaimOut",
    "CitationOut",
    "RunCallOut",
    "VerificationOut",
    "CoverageOut",
    "SkippedOut",
    "RetrievalConfigOut",
    "VectorSpaceOut",
    "PassageChunkOut",
    "PassageNeighborsOut",
    "AskOut",
    "AskRequest",
    "CorpusCountsOut",
    "CorpusListOut",
    "CorpusSummaryOut",
    "DedupGroupOut",
    "DedupGroupSourcesOut",
    "DedupOut",
    "DeleteOut",
    "DocumentOut",
    "IndexGenerationListOut",
    "IndexGenerationOut",
    "LiveOut",
    "MAX_METADATA_BYTES",
    "MetaOut",
    "PaginationOut",
    "PullOut",
    "ReadyOut",
    "ReindexRequest",
    "RuntimeOut",
    "SourceDetailOut",
    "SourceImportTextRequest",
    "SourceListOut",
    "SourceOut",
    "SourcePatchRequest",
    "VersionCreateRequest",
    "VersionOut",
    "WorkspaceCreateRequest",
    "WorkspaceDeleteOut",
    "WorkspaceListOut",
    "WorkspaceOut",
    "CareerReportRequest",
    "CareerReportOut",
    "CareerReportListOut",
    "CareerReportListItemOut",
    "CareerSampleOut",
    "SkillMatrixOut",
    "ProfileEvidenceOut",
    "RequirementEvidenceOut",
    "RequirementOut",
    "RequirementPatchRequest",
    "SkillDetailOut",
    "AlternativeGroupOut",
    "AlternativeSkillOut",
    "ConflictOut",
    "RecommendationOut",
    "RecommendationCriteriaOut",
    "SalaryOut",
    "CareerReportVersionOut",
    "UnrecognizedDocumentOut",
]
