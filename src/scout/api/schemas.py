from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    field_validator,
    model_validator,
)

from scout.corpus.fixtures import FixtureCitation, FixtureClaim
from scout.corpus.generator import DocumentKind
from scout.corpus.text import normalize_text
from scout.limits import (
    MAX_METADATA_BYTES,
    MAX_NORMALIZED_CONTENT_CHARS,
    MAX_RAW_CONTENT_CHARS,
    MAX_SOURCE_URI_CHARS,
    MAX_TITLE_CHARS,
    MAX_WORKSPACE_TITLE_CHARS,
    ensure_text_clean,
    validate_metadata_value,
)

Mode = Literal["demo", "live"]
Integrity = Literal["ok", "empty", "mismatch"]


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


__all__ = [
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
    "WorkspaceListOut",
    "WorkspaceOut",
]
